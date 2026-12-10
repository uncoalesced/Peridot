// Adapted from PolyStrata `terminal/crates/strata-gguf-preflight` (MIT License,
// Copyright (c) 2026 Niko1221 and the Strata contributors; full text in LICENSE-strata).
// Peridot changes (2026-12-08, uncoalesced): the report also carries the tensor directory
// (name, byte size, dtype), `general.name` and the integer keys the tier planner reads,
// plus split-shard helpers that mirror core_system/tiering/gguf_dir.py.
//
//! Bounded, constant-memory read of GGUF v3 metadata needed for Strata import preview.
//!
//! Reads tensor directory entries and checks their declared byte ranges without
//! reading tensor payloads or establishing provenance. Mirrors `strata_control/gguf_preflight.py`.

use std::collections::BTreeMap;
use std::fmt;
use std::fs::{self, File};
use std::io::{BufReader, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

pub const MAX_HEADER_BYTES: u64 = 64 * 1024 * 1024;
pub const MAX_METADATA_KEYS: u64 = 4096;
pub const MAX_STRING_BYTES: u64 = 1024 * 1024;
pub const MAX_ARRAY_ITEMS: u64 = 500_000;
pub const MAX_TENSORS: u64 = 100_000;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PreflightError {
    pub message: String,
    pub code: i32,
}

impl PreflightError {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            code: 5,
        }
    }
}

impl fmt::Display for PreflightError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.message)
    }
}

impl std::error::Error for PreflightError {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TensorInfo {
    pub name: String,
    pub size_bytes: u64,
    pub dtype: String,
}

/// Metadata keys (suffixes after `<arch>.`) whose integer values are kept in `uint_keys`.
pub const META_SUFFIXES: [&str; 7] = [
    ".block_count",
    ".attention.head_count",
    ".attention.head_count_kv",
    ".attention.key_length",
    ".embedding_length",
    ".full_attention_interval",
    ".expert_count",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PreflightReport {
    pub general_name: Option<String>,
    pub uint_keys: BTreeMap<String, u64>,
    pub tensors: Vec<TensorInfo>,
    pub architecture: Option<String>,
    pub projector_type: Option<String>,
    pub tokenizer_model: Option<String>,
    pub tokenizer_tokens_present: bool,
    pub tokenizer_merges_present: bool,
    pub tensor_count_reported: u64,
    pub tensor_count_scanned: u64,
    pub tensor_types: BTreeMap<String, u64>,
    pub expert_tensor_types: BTreeMap<String, u64>,
    pub header_bytes_scanned: u64,
    pub payload_bytes_required: u64,
    pub payload_extent_valid: bool,
}

impl PreflightReport {
    pub fn to_json(&self) -> String {
        fn opt_str(v: &Option<String>) -> String {
            match v {
                Some(s) => json_escape(s),
                None => "null".to_string(),
            }
        }
        fn map_json(m: &BTreeMap<String, u64>) -> String {
            let mut out = String::from("{");
            for (i, (k, v)) in m.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&format!("{}:{}", json_escape(k), v));
            }
            out.push('}');
            out
        }
        format!(
            "{{\"architecture\":{},\"projector_type\":{},\"tokenizer_model\":{},\"tokenizer_tokens_present\":{},\"tokenizer_merges_present\":{},\"tensor_count_reported\":{},\"tensor_count_scanned\":{},\"tensor_types\":{},\"expert_tensor_types\":{},\"header_bytes_scanned\":{},\"payload_bytes_required\":{},\"payload_extent_valid\":{}}}",
            opt_str(&self.architecture),
            opt_str(&self.projector_type),
            opt_str(&self.tokenizer_model),
            self.tokenizer_tokens_present,
            self.tokenizer_merges_present,
            self.tensor_count_reported,
            self.tensor_count_scanned,
            map_json(&self.tensor_types),
            map_json(&self.expert_tensor_types),
            self.header_bytes_scanned,
            self.payload_bytes_required,
            self.payload_extent_valid,
        )
    }
}

pub fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn scalar_bytes(kind: u32) -> Option<u64> {
    match kind {
        0 | 1 | 7 => Some(1),
        2 | 3 => Some(2),
        4..=6 => Some(4),
        10..=12 => Some(8),
        _ => None,
    }
}

/// Returns `(type_name, block_elements, block_bytes)` matching `tools/gguf_reader.py`.
fn ggml_type_geometry(type_id: u32) -> Option<(&'static str, u64, u64)> {
    match type_id {
        0 => Some(("F32", 1, 4)),
        1 => Some(("F16", 1, 2)),
        2 => Some(("Q4_0", 32, 18)),
        3 => Some(("Q4_1", 32, 20)),
        6 => Some(("Q5_0", 32, 22)),
        7 => Some(("Q5_1", 32, 24)),
        8 => Some(("Q8_0", 32, 34)),
        9 => Some(("Q8_1", 32, 36)),
        10 => Some(("Q2_K", 256, 84)),
        11 => Some(("Q3_K", 256, 110)),
        12 => Some(("Q4_K", 256, 144)),
        13 => Some(("Q5_K", 256, 176)),
        14 => Some(("Q6_K", 256, 210)),
        15 => Some(("Q8_K", 256, 292)),
        16 => Some(("IQ2_XXS", 256, 66)),
        17 => Some(("IQ2_XS", 256, 74)),
        18 => Some(("IQ3_XXS", 256, 98)),
        19 => Some(("IQ1_S", 256, 50)),
        20 => Some(("IQ4_NL", 32, 18)),
        21 => Some(("IQ3_S", 256, 110)),
        22 => Some(("IQ2_S", 256, 82)),
        23 => Some(("IQ4_XS", 256, 136)),
        24 => Some(("I8", 1, 1)),
        25 => Some(("I16", 1, 2)),
        26 => Some(("I32", 1, 4)),
        27 => Some(("I64", 1, 8)),
        28 => Some(("F64", 1, 8)),
        29 => Some(("IQ1_M", 256, 56)),
        30 => Some(("BF16", 1, 2)),
        39 => Some(("MXFP4", 32, 17)),
        40 => Some(("NVFP4", 64, 36)),
        42 => Some(("Q2_0", 64, 18)),
        143 => Some(("PTQ1_0", 128, 28)),
        144 => Some(("TQ2_T", 128, 34)),
        145 => Some(("TQK6", 128, 26)),
        146 => Some(("TQK7", 128, 30)),
        147 => Some(("TQP5", 128, 42)),
        148 => Some(("TQP6", 128, 50)),
        149 => Some(("TQP7", 128, 58)),
        _ => None,
    }
}

struct BoundedReader<R: Read + Seek> {
    stream: R,
    limit: u64,
    used: u64,
}

impl<R: Read + Seek> BoundedReader<R> {
    fn new(stream: R, file_size: u64) -> Self {
        Self {
            stream,
            limit: file_size.min(MAX_HEADER_BYTES),
            used: 0,
        }
    }

    fn check_avail(&self, count: u64) -> Result<(), PreflightError> {
        match self.used.checked_add(count) {
            Some(end) if end <= self.limit => Ok(()),
            _ => Err(PreflightError::new(
                "GGUF metadata exceeds the bounded inspection limit",
            )),
        }
    }

    fn take_exact(&mut self, buf: &mut [u8]) -> Result<(), PreflightError> {
        let count = buf.len() as u64;
        self.check_avail(count)?;
        let mut read = 0usize;
        while read < buf.len() {
            match self.stream.read(&mut buf[read..]) {
                Ok(0) => return Err(PreflightError::new("GGUF metadata is truncated")),
                Ok(n) => read += n,
                Err(_) => return Err(PreflightError::new("GGUF metadata could not be read")),
            }
        }
        self.used += count;
        Ok(())
    }

    fn skip(&mut self, count: u64) -> Result<(), PreflightError> {
        self.check_avail(count)?;
        if count <= 64 * 1024 {
            let mut left = count as usize;
            let mut scratch = [0u8; 4096];
            while left > 0 {
                let chunk = left.min(scratch.len());
                match self.stream.read(&mut scratch[..chunk]) {
                    Ok(0) => return Err(PreflightError::new("GGUF metadata is truncated")),
                    Ok(n) => left -= n,
                    Err(_) => return Err(PreflightError::new("GGUF metadata could not be read")),
                }
            }
            self.used += count;
            return Ok(());
        }
        let offset = i64::try_from(count)
            .map_err(|_| PreflightError::new("GGUF metadata exceeds the bounded inspection limit"))?;
        self.stream
            .seek(SeekFrom::Current(offset))
            .map_err(|_| PreflightError::new("GGUF metadata could not be read"))?;
        self.used += count;
        Ok(())
    }

    fn u32(&mut self) -> Result<u32, PreflightError> {
        let mut buf = [0u8; 4];
        self.take_exact(&mut buf)?;
        Ok(u32::from_le_bytes(buf))
    }

    fn u64(&mut self) -> Result<u64, PreflightError> {
        let mut buf = [0u8; 8];
        self.take_exact(&mut buf)?;
        Ok(u64::from_le_bytes(buf))
    }

    fn string(&mut self, capture: bool) -> Result<Option<String>, PreflightError> {
        let size = self.u64()?;
        if size > MAX_STRING_BYTES {
            return Err(PreflightError::new(
                "GGUF metadata string is too large to inspect",
            ));
        }
        if !capture {
            self.skip(size)?;
            return Ok(None);
        }
        let mut buf = vec![0u8; size as usize];
        self.take_exact(&mut buf)?;
        let s = String::from_utf8(buf)
            .map_err(|_| PreflightError::new("GGUF metadata has invalid UTF-8"))?;
        Ok(Some(s))
    }

    fn skip_or_capture_value(
        &mut self,
        kind: u32,
        capture_str: bool,
        capture_uint: bool,
    ) -> Result<MetaValue, PreflightError> {
        match kind {
            8 => Ok(MetaValue::String(self.string(capture_str)?)),
            9 => {
                let elem_type = self.u32()?;
                let count = self.u64()?;
                if count > MAX_ARRAY_ITEMS {
                    return Err(PreflightError::new(
                        "GGUF metadata array exceeds the inspection limit",
                    ));
                }
                if capture_uint && count > 0 && int_kind(elem_type) {
                    let first = self.int_value(elem_type)?;
                    let sz = scalar_bytes(elem_type).unwrap_or(0);
                    let rest = (count - 1).checked_mul(sz).ok_or_else(|| {
                        PreflightError::new("GGUF metadata exceeds the bounded inspection limit")
                    })?;
                    self.skip(rest)?;
                    return Ok(match first {
                        Some(v) => MetaValue::Uint(elem_type, v),
                        None => MetaValue::Skipped,
                    });
                }
                if elem_type == 8 {
                    for _ in 0..count {
                        self.string(false)?;
                    }
                } else if let Some(sz) = scalar_bytes(elem_type) {
                    let total = count.checked_mul(sz).ok_or_else(|| {
                        PreflightError::new("GGUF metadata exceeds the bounded inspection limit")
                    })?;
                    self.skip(total)?;
                } else {
                    return Err(PreflightError::new(
                        "GGUF metadata has an unsupported array type",
                    ));
                }
                Ok(MetaValue::Array(elem_type, count))
            }
            _ => {
                let sz = scalar_bytes(kind).ok_or_else(|| {
                    PreflightError::new("GGUF metadata has an unsupported value type")
                })?;
                if capture_uint && int_kind(kind) {
                    return Ok(match self.int_value(kind)? {
                        Some(v) => MetaValue::Uint(kind, v),
                        None => MetaValue::Skipped, // negative: treated as absent
                    });
                }
                self.skip(sz)?;
                Ok(MetaValue::Skipped)
            }
        }
    }
}

fn int_kind(kind: u32) -> bool {
    matches!(kind, 0..=5 | 10 | 11)
}

impl<R: Read + Seek> BoundedReader<R> {
    /// One little-endian integer of GGUF value type `kind`; None when it is negative.
    fn int_value(&mut self, kind: u32) -> Result<Option<u64>, PreflightError> {
        let sz = scalar_bytes(kind).unwrap_or(0) as usize;
        let mut buf = [0u8; 8];
        self.take_exact(&mut buf[..sz])?;
        let raw = u64::from_le_bytes(buf);
        let signed = matches!(kind, 1 | 3 | 5 | 11);
        let neg = signed && sz > 0 && buf[sz - 1] & 0x80 != 0;
        Ok(if neg { None } else { Some(raw) })
    }
}

enum MetaValue {
    String(Option<String>),
    Uint(u32, u64),
    Array(u32, u64),
    Skipped,
}

pub fn real_model_file(path: &Path) -> Result<PathBuf, PreflightError> {
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let is_link = fs::symlink_metadata(path)
        .map(|m| m.file_type().is_symlink())
        .unwrap_or(false);
    let target = fs::canonicalize(path).map_err(|_| {
        if is_link {
            PreflightError::new(format!("{name} is a link to a file that is not there"))
        } else {
            PreflightError::new(format!("{name} is missing"))
        }
    })?;
    let meta = fs::metadata(&target).map_err(|_| PreflightError::new(format!("{name} is missing")))?;
    if !meta.is_file() {
        return Err(PreflightError::new("GGUF shard must be a regular file"));
    }
    Ok(target)
}

pub fn inspect_metadata(path: &Path) -> Result<PreflightReport, PreflightError> {
    let target = real_model_file(path)?;
    let file = File::open(&target).map_err(|_| PreflightError::new("GGUF metadata could not be read"))?;
    let details = file
        .metadata()
        .map_err(|_| PreflightError::new("GGUF metadata could not be read"))?;
    if !details.is_file() {
        return Err(PreflightError::new("GGUF shard must be a regular file"));
    }
    let file_size = details.len();
    let mut reader = BoundedReader::new(BufReader::with_capacity(64 * 1024, file), file_size);

    let mut magic = [0u8; 4];
    reader.take_exact(&mut magic)?;
    if &magic != b"GGUF" {
        return Err(PreflightError::new("file does not begin with a GGUF header"));
    }
    let version = reader.u32()?;
    let tensors = reader.u64()?;
    let keys = reader.u64()?;
    if version != 3 {
        return Err(PreflightError::new("Strata metadata preflight requires GGUF v3"));
    }
    if tensors > MAX_TENSORS || keys > MAX_METADATA_KEYS {
        return Err(PreflightError::new(
            "GGUF tensor or metadata count exceeds the inspection limit",
        ));
    }

    let mut architecture: Option<String> = None;
    let mut general_name: Option<String> = None;
    let mut uint_keys: BTreeMap<String, u64> = BTreeMap::new();
    let mut projector_type: Option<String> = None;
    let mut tokenizer_model: Option<String> = None;
    let mut tokenizer_tokens_present = false;
    let mut tokenizer_merges_present = false;
    let mut alignment: Option<u64> = None;
    let mut bad_alignment = false;

    for _ in 0..keys {
        let key = reader
            .string(true)?
            .ok_or_else(|| PreflightError::new("GGUF metadata key is invalid or too long"))?;
        if key.len() > 256 {
            return Err(PreflightError::new(
                "GGUF metadata key is invalid or too long",
            ));
        }
        let value_type = reader.u32()?;
        let is_capture_str = matches!(
            key.as_str(),
            "general.architecture" | "tokenizer.ggml.model" | "clip.projector_type"
        );
        if is_capture_str && value_type != 8 {
            return Err(PreflightError::new(
                "GGUF architecture or tokenizer model is not a string",
            ));
        }
        let is_alignment = key == "general.alignment";
        let want_uint = is_alignment || META_SUFFIXES.iter().any(|sfx| key.ends_with(sfx));
        let is_name = key == "general.name" && value_type == 8;
        let val = reader.skip_or_capture_value(value_type, is_capture_str || is_name, want_uint)?;
        if let MetaValue::Uint(_, v) = val {
            if !is_alignment {
                uint_keys.insert(key.clone(), v);
            }
        }
        match key.as_str() {
            "general.architecture" => {
                if let MetaValue::String(s) = val {
                    architecture = s;
                }
            }
            "general.name" => {
                if let MetaValue::String(s) = val {
                    general_name = s;
                }
            }
            "clip.projector_type" => {
                if let MetaValue::String(s) = val {
                    projector_type = s;
                }
            }
            "tokenizer.ggml.model" => {
                if let MetaValue::String(s) = val {
                    tokenizer_model = s;
                }
            }
            "tokenizer.ggml.tokens" => {
                if let MetaValue::Array(elem_t, count) = val {
                    tokenizer_tokens_present = elem_t == 8 && count > 0;
                }
            }
            "tokenizer.ggml.merges" => {
                if let MetaValue::Array(elem_t, count) = val {
                    tokenizer_merges_present = elem_t == 8 && count > 0;
                }
            }
            "general.alignment" => match val {
                MetaValue::Uint(4 | 10, v) => {
                    alignment = Some(v);
                    bad_alignment = false;
                }
                _ => {
                    bad_alignment = true;
                }
            },
            _ => {}
        }
    }

    if bad_alignment {
        return Err(PreflightError::new("GGUF tensor alignment is invalid"));
    }
    let alignment = alignment.unwrap_or(32);
    if !(1..=4096).contains(&alignment) || (alignment & (alignment - 1)) != 0 {
        return Err(PreflightError::new("GGUF tensor alignment is invalid"));
    }

    let mut tensor_types: BTreeMap<String, u64> = BTreeMap::new();
    let mut expert_tensor_types: BTreeMap<String, u64> = BTreeMap::new();
    let mut required_payload_bytes: u64 = 0;
    let mut extents: Vec<(u64, u64)> = Vec::with_capacity(tensors as usize);
    let mut tensor_dir: Vec<TensorInfo> = Vec::with_capacity(tensors as usize);

    for _ in 0..tensors {
        let name = reader
            .string(true)?
            .ok_or_else(|| PreflightError::new("GGUF tensor name is invalid or too long"))?;
        if name.is_empty() || name.len() > 256 {
            return Err(PreflightError::new(
                "GGUF tensor name is invalid or too long",
            ));
        }
        let dimensions = reader.u32()?;
        if !(1..=8).contains(&dimensions) {
            return Err(PreflightError::new(
                "GGUF tensor dimension count is invalid",
            ));
        }
        let mut elements: u64 = 1;
        for _ in 0..dimensions {
            let size = reader.u64()?;
            if size == 0 || size > 1_000_000_000 || elements > (i64::MAX as u64) / size {
                return Err(PreflightError::new("GGUF tensor shape is invalid"));
            }
            elements *= size;
        }
        let type_id = reader.u32()?;
        let offset = reader.u64()?;
        let (type_name, block_elems, block_bytes) = ggml_type_geometry(type_id)
            .ok_or_else(|| PreflightError::new("GGUF tensor has an unsupported encoding or shape"))?;
        if elements % block_elems != 0 {
            return Err(PreflightError::new(
                "GGUF tensor has an unsupported encoding or shape",
            ));
        }
        if offset % alignment != 0 {
            return Err(PreflightError::new("GGUF tensor offset is not aligned"));
        }
        let byte_len = (elements / block_elems)
            .checked_mul(block_bytes)
            .ok_or_else(|| PreflightError::new("GGUF tensor shape is invalid"))?;
        let needed = offset
            .checked_add(byte_len)
            .ok_or_else(|| PreflightError::new("GGUF tensor shape is invalid"))?;
        required_payload_bytes = required_payload_bytes.max(needed);
        extents.push((offset, needed));
        tensor_dir.push(TensorInfo { name: name.clone(), size_bytes: byte_len, dtype: type_name.to_string() });
        *tensor_types.entry(type_name.to_string()).or_insert(0) += 1;
        if name.contains("_exps") || name.contains(".experts.") {
            *expert_tensor_types.entry(type_name.to_string()).or_insert(0) += 1;
        }
    }

    let data_start = reader
        .used
        .checked_add(alignment - 1)
        .map(|v| (v / alignment) * alignment)
        .ok_or_else(|| PreflightError::new("GGUF tensor alignment is invalid"))?;

    extents.sort_unstable();
    for pair in extents.windows(2) {
        if pair[1].0 < pair[0].1 {
            return Err(PreflightError::new("GGUF tensor byte ranges overlap"));
        }
    }
    if tensors > 0
        && data_start
            .checked_add(required_payload_bytes)
            .map_or(true, |end| end > file_size)
    {
        return Err(PreflightError::new(
            "GGUF tensor payload is shorter than its directory requires",
        ));
    }
    if tensors == 1 {
        let end = data_start + required_payload_bytes;
        if file_size.saturating_sub(end) >= 64 {
            return Err(PreflightError::new(
                "single-tensor GGUF shard has unexplained trailing bytes",
            ));
        }
    }

    Ok(PreflightReport {
        general_name,
        uint_keys,
        tensors: tensor_dir,
        architecture,
        projector_type,
        tokenizer_model,
        tokenizer_tokens_present,
        tokenizer_merges_present,
        tensor_count_reported: tensors,
        tensor_count_scanned: tensors,
        tensor_types,
        expert_tensor_types,
        header_bytes_scanned: reader.used,
        payload_bytes_required: required_payload_bytes,
        payload_extent_valid: true,
    })
}

// ----------------------------------------------------------------------------- Peridot additions

/// `stem-00001-of-0000N.gguf` -> (stem, total). Same rule as gguf_dir.SPLIT_RE (case-insensitive).
fn split_name(file: &str) -> Option<(&str, u32)> {
    let lower = file.to_ascii_lowercase();
    let body = lower.strip_suffix(".gguf")?;
    if body.len() < 15 || !file.is_char_boundary(body.len() - 15) {
        return None;
    }
    let tail = &body[body.len() - 15..]; // "-00001-of-00003"
    let b = tail.as_bytes();
    let digits = |r: std::ops::Range<usize>| b[r].iter().all(u8::is_ascii_digit);
    if b[0] != b'-' || !digits(1..6) || &tail[6..10] != "-of-" || !digits(10..15) {
        return None;
    }
    Some((&file[..body.len() - 15], tail[10..15].parse().ok()?))
}

/// Every shard of a split GGUF in order, or `[path]`. Errors if one is missing.
pub fn shard_paths(path: &Path) -> Result<Vec<PathBuf>, PreflightError> {
    let file = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let Some((stem, total)) = split_name(&file) else { return Ok(vec![path.to_path_buf()]) };
    let shards: Vec<PathBuf> =
        (1..=total).map(|i| path.with_file_name(format!("{stem}-{i:05}-of-{total:05}.gguf"))).collect();
    let missing: Vec<String> = shards
        .iter()
        .filter(|s| !s.is_file())
        .map(|s| s.file_name().unwrap_or_default().to_string_lossy().into_owned())
        .collect();
    if !missing.is_empty() {
        return Err(PreflightError::new(format!("Split GGUF is missing shard(s): {missing:?}")));
    }
    Ok(shards)
}

/// gguf_dir.read_tensor_dir: the tensor directory across all shards.
pub fn read_tensor_dir(path: &Path) -> Result<Vec<TensorInfo>, PreflightError> {
    let mut out = Vec::new();
    for shard in shard_paths(path)? {
        out.extend(inspect_metadata(&shard)?.tensors);
    }
    Ok(out)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ModelMeta {
    pub name: String,
    pub family: String,
    pub n_layers: u64,
    pub n_experts: u64,
    pub kv_bytes_per_token_f16: u64,
}

/// gguf_dir.read_model_meta from an already-read first-shard report. Missing keys degrade to 0.
pub fn model_meta(report: &PreflightReport, path: &Path) -> ModelMeta {
    let arch = report.architecture.clone().unwrap_or_default();
    let g = |k: &str| report.uint_keys.get(&format!("{arch}.{k}")).copied().unwrap_or(0);
    let (layers, heads, kv_heads) = (g("block_count"), g("attention.head_count"), g("attention.head_count_kv"));
    let head_dim = match g("attention.key_length") {
        0 if heads != 0 => g("embedding_length") / heads,
        v => v,
    };
    // shortcut: hybrid (DeltaNet) models keep KV only on every full_attention_interval-th layer.
    let fai = g("full_attention_interval");
    let attn_layers = if fai != 0 { layers / fai } else { layers };
    let n_experts = g("expert_count");
    let stem = path.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    ModelMeta {
        name: report.general_name.clone().filter(|n| !n.is_empty()).unwrap_or(stem),
        family: arch,
        n_layers: layers,
        n_experts,
        kv_bytes_per_token_f16: 2 * (if kv_heads != 0 { kv_heads } else { heads }) * head_dim * 2 * attn_layers,
    }
}

pub fn read_model_meta(path: &Path) -> Result<ModelMeta, PreflightError> {
    let first = shard_paths(path)?.remove(0);
    Ok(model_meta(&inspect_metadata(&first)?, path))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_path(name: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!("strata_gguf_test_{name}_{nanos}.gguf"))
    }

    fn push_str(buf: &mut Vec<u8>, s: &str) {
        buf.extend_from_slice(&(s.len() as u64).to_le_bytes());
        buf.extend_from_slice(s.as_bytes());
    }

    fn build_gguf(
        tensors: &[(&str, &[u64], u32, u64)],
        arch: Option<&str>,
        payload_len: usize,
    ) -> Vec<u8> {
        let mut buf = Vec::new();
        buf.extend_from_slice(b"GGUF");
        buf.extend_from_slice(&3u32.to_le_bytes());
        buf.extend_from_slice(&(tensors.len() as u64).to_le_bytes());
        let key_count = if arch.is_some() { 2u64 } else { 0u64 };
        buf.extend_from_slice(&key_count.to_le_bytes());
        if let Some(a) = arch {
            push_str(&mut buf, "general.architecture");
            buf.extend_from_slice(&8u32.to_le_bytes());
            push_str(&mut buf, a);

            push_str(&mut buf, "tokenizer.ggml.tokens");
            buf.extend_from_slice(&9u32.to_le_bytes());
            buf.extend_from_slice(&8u32.to_le_bytes());
            buf.extend_from_slice(&2u64.to_le_bytes());
            push_str(&mut buf, "a");
            push_str(&mut buf, "b");
        }
        for (name, dims, tid, off) in tensors {
            push_str(&mut buf, name);
            buf.extend_from_slice(&(dims.len() as u32).to_le_bytes());
            for d in *dims {
                buf.extend_from_slice(&d.to_le_bytes());
            }
            buf.extend_from_slice(&tid.to_le_bytes());
            buf.extend_from_slice(&off.to_le_bytes());
        }
        let aligned = buf.len().div_ceil(32) * 32;
        buf.resize(aligned + payload_len, 0);
        buf
    }

    #[test]
    fn valid_two_tensor_shard() {
        let p = temp_path("valid");
        // F32 4 elems = 16 B at off 0; Q4_0 32 elems = 18 B at off 32 -> needed 50 B
        let data = build_gguf(
            &[("blk.0.norm.weight", &[4], 0, 0), ("blk.0.ffn_gate_exps.weight", &[32], 2, 32)],
            Some("qwen3next"),
            50,
        );
        File::create(&p).unwrap().write_all(&data).unwrap();
        let rep = inspect_metadata(&p).unwrap();
        let _ = fs::remove_file(&p);
        assert_eq!(rep.architecture.as_deref(), Some("qwen3next"));
        assert!(rep.tokenizer_tokens_present);
        assert!(!rep.tokenizer_merges_present);
        assert_eq!(rep.tensor_count_scanned, 2);
        assert_eq!(rep.tensor_types.get("F32"), Some(&1));
        assert_eq!(rep.expert_tensor_types.get("Q4_0"), Some(&1));
        assert_eq!(rep.payload_bytes_required, 50);
    }

    #[test]
    fn rejects_overlapping_tensors() {
        let p = temp_path("overlap");
        let data = build_gguf(&[("a", &[32], 0, 0), ("b", &[32], 0, 32)], None, 256);
        File::create(&p).unwrap().write_all(&data).unwrap();
        let err = inspect_metadata(&p).unwrap_err();
        let _ = fs::remove_file(&p);
        assert_eq!(err.message, "GGUF tensor byte ranges overlap");
    }

    #[test]
    fn rejects_single_tensor_trailing_bytes() {
        let p = temp_path("trailing");
        let data = build_gguf(&[("a", &[4], 0, 0)], None, 16 + 64);
        File::create(&p).unwrap().write_all(&data).unwrap();
        let err = inspect_metadata(&p).unwrap_err();
        let _ = fs::remove_file(&p);
        assert_eq!(
            err.message,
            "single-tensor GGUF shard has unexplained trailing bytes"
        );
    }

    #[test]
    fn tensor_dir_sizes_and_meta_keys() {
        let p = temp_path("meta");
        let mut buf = Vec::new();
        buf.extend_from_slice(b"GGUF");
        buf.extend_from_slice(&3u32.to_le_bytes());
        buf.extend_from_slice(&2u64.to_le_bytes());
        buf.extend_from_slice(&6u64.to_le_bytes());
        push_str(&mut buf, "general.architecture");
        buf.extend_from_slice(&8u32.to_le_bytes());
        push_str(&mut buf, "qwen4");
        push_str(&mut buf, "general.name");
        buf.extend_from_slice(&8u32.to_le_bytes());
        push_str(&mut buf, "Tiny");
        push_str(&mut buf, "qwen4.block_count");
        buf.extend_from_slice(&4u32.to_le_bytes());
        buf.extend_from_slice(&40u32.to_le_bytes());
        push_str(&mut buf, "qwen4.attention.head_count");
        buf.extend_from_slice(&5i32.to_le_bytes());
        buf.extend_from_slice(&16i32.to_le_bytes());
        push_str(&mut buf, "qwen4.attention.head_count_kv"); // per-layer array: first element wins
        buf.extend_from_slice(&9u32.to_le_bytes());
        buf.extend_from_slice(&4u32.to_le_bytes());
        buf.extend_from_slice(&2u64.to_le_bytes());
        buf.extend_from_slice(&2u32.to_le_bytes());
        buf.extend_from_slice(&0u32.to_le_bytes());
        push_str(&mut buf, "qwen4.full_attention_interval");
        buf.extend_from_slice(&10u32.to_le_bytes());
        buf.extend_from_slice(&4u64.to_le_bytes());
        for (name, dims, tid, off) in [("token_embd.weight", 512u64, 12u32, 0u64), ("blk.0.attn_norm.weight", 4, 0, 288)] {
            push_str(&mut buf, name);
            buf.extend_from_slice(&1u32.to_le_bytes());
            buf.extend_from_slice(&dims.to_le_bytes());
            buf.extend_from_slice(&tid.to_le_bytes());
            buf.extend_from_slice(&off.to_le_bytes());
        }
        let aligned = buf.len().div_ceil(32) * 32;
        buf.resize(aligned + 288 + 16, 0);
        File::create(&p).unwrap().write_all(&buf).unwrap();
        let rep = inspect_metadata(&p).unwrap();
        let meta = model_meta(&rep, &p);
        let _ = fs::remove_file(&p);
        assert_eq!(rep.tensors[0], TensorInfo { name: "token_embd.weight".into(), size_bytes: 288, dtype: "Q4_K".into() });
        assert_eq!(rep.tensors[1].size_bytes, 16);
        assert_eq!(meta.name, "Tiny");
        assert_eq!((meta.n_layers, meta.n_experts), (40, 0));
        // no key_length and no embedding_length: head_dim 0, so 0 bytes, as the Python reader gives
        assert_eq!(meta.kv_bytes_per_token_f16, 0);
        assert_eq!(rep.uint_keys.get("qwen4.attention.head_count_kv"), Some(&2));
        assert_eq!(rep.uint_keys.get("qwen4.full_attention_interval"), Some(&4));
    }

    #[test]
    fn split_names_and_missing_shards() {
        assert_eq!(split_name("Qwen4-UD-00001-of-00002.gguf"), Some(("Qwen4-UD", 2)));
        assert_eq!(split_name("x-00001-OF-00002.GGUF"), Some(("x", 2)));
        assert_eq!(split_name("plain.gguf"), None);
        let dir = std::env::temp_dir();
        let err = shard_paths(&dir.join("nope_shard-00001-of-00002.gguf")).unwrap_err();
        assert!(err.message.contains("missing shard"));
        assert_eq!(shard_paths(&dir.join("one.gguf")).unwrap(), vec![dir.join("one.gguf")]);
    }
}
