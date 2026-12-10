# Failure state diagrams

These Mermaid diagrams show how the kernel catches low-level failures through its asynchronous event queue and finite state machine (FSM).

## VRAM Watchdog Panic & Recovery

The VRAM watchdog thread panics the kernel when VRAM passes the critical threshold outside `INFERENCE` and `FAH_ACTIVE`. The diagram shows the normal flow and where failures branch off.

```mermaid
stateDiagram-v2
    [*] --> BOOT
    BOOT --> IDLE : Boot sequence complete
    
    state IDLE {
        [*] --> Waiting
        Waiting --> FAH_ACTIVE : Research threshold met & research_allowed=true
        FAH_ACTIVE --> IDLE : Research interrupted or disabled
        Waiting --> INTERRUPT_WAIT : Prompt received
    }
    
    INTERRUPT_WAIT --> VRAM_PURGE : Initiate hardware handoff
    VRAM_PURGE --> INFERENCE : Hardware cleared successfully
    INFERENCE --> COOLDOWN : LLM payload complete
    COOLDOWN --> IDLE : Return to standby
    
    %% Failure paths from watchdog
    state "Watchdog Monitor" as Watchdog
    Watchdog : Polls VRAM every 100ms
    Watchdog --> IDLE : Normal operation (VRAM < CRITICAL)
    Watchdog --> PANIC_VRAM : Critical VRAM & not in INFERENCE/FAH_ACTIVE
    
    state PANIC_VRAM {
        [*] --> PanicState
        PanicState --> [*] : Kernel panic triggered
    }
    
    PANIC_VRAM --> [*] : Return 503 error, discard prompt
    [*] --> COOLDOWN : Safe transition via FSM
    COOLDOWN --> IDLE : Reset to standby
    
    %% Alternative panic triggers
    Watchdog --> PANIC_TIMEOUT : FAH hang detected (>2.0s)
    state PANIC_TIMEOUT {
        [*] --> TimeoutPanic
        TimeoutPanic --> [*] : FAH failed to release VRAM
    }
    PANIC_TIMEOUT --> [*] : Return 503 error
    [*] --> COOLDOWN : Safe transition
```

### Failure states

- `PANIC_VRAM`: VRAM use exceeds `CRITICAL_VRAM_MB` (total VRAM minus 100MB) while the kernel is not in `INFERENCE` or `FAH_ACTIVE`.
- `PANIC_TIMEOUT`: Folding@Home does not yield VRAM within 2.0 seconds of the pause signal.
- Both panic states move to `COOLDOWN` through the FSM's `orchestrator_loop`. In `PANIC` the kernel also returns to `IDLE` on its own once VRAM drops back under the threshold.

## Autonomous RAG Degradation

The semantic router in `server.py` times each vector search and adjusts the retrieval depth (`top_k`) to match.

```mermaid
stateDiagram-v2
    [*] --> IDLE_Router
    state IDLE_Router {
        [*] --> ReceiveQuery
        ReceiveQuery --> EmbedQuery : Generate query vector
        EmbedQuery --> StartTimer : Start precision timer
        StartTimer --> ExecuteSearch : vault.search(query_vector, top_k=current_depth)
        ExecuteSearch --> StopTimer : Stop timer
        StopTimer --> MeasureLatency : latency_ms = elapsed * 1000
        MeasureLatency --> EvaluateThreshold : Compare to RETRIEVAL_LATENCY_THRESHOLD_MS (100ms)
        
        state EvaluateThreshold {
            [*] --> LatencyOK : latency_ms ≤ 100ms
            [*] --> LatencyHIGH : latency_ms > 100ms
        }
        
        LatencyOK --> UpdateDepthOK : Increase depth (recovery)
        LatencyHIGH --> UpdateDepthHIGH : Decrease depth (throttling)
        
        UpdateDepthOK --> ApplyDepth : current_depth = min(current_depth + 0.5, 6)
        UpdateDepthHIGH --> ApplyDepth : current_depth = max(current_depth - 2, 1)
        
        ApplyDepth --> ProcessResults : Process retrieved chunks
        ProcessResults --> [*] : Return context for LLM
        
        %% Depth bounds
        UpdateDepthOK --> DepthMaxCheck : Is current_depth ≥ 6?
        DepthMaxCheck --> YesOK : Yes
        DepthMaxCheck --> NoOK : No
        YesOK --> ApplyDepth : current_depth = 6
        NoOK --> ApplyDepth : Apply normal increase
        
        UpdateDepthHIGH --> DepthMinCheck : Is current_depth ≤ 1?
        DepthMinCheck --> YesHIGH : Yes
        DepthMinCheck --> NoHIGH : No
        YesHIGH --> ApplyDepth : current_depth = 1
        NoHIGH --> ApplyDepth : Apply normal decrease
    }
    
    %% Global depth variable shared across requests
    note right of IDLE_Router
        current_retrieval_depth is a global variable
        initialized to 6 (full depth)
        ranges from 1 to 6
    end
```

### Degradation behavior

- Latency at or under 100ms: depth rises by 0.5 per search toward the maximum of 6.
- Latency over 100ms: depth drops by 2 to reduce load.
- Depth stays between 1 and 6, so retrieval keeps working.
- Each throttling event is logged through GhostLogger.

## Combined Failure & Recovery Flow

How both failure mechanisms fit into the kernel state machine.

```mermaid
stateDiagram-v2
    [*] --> BOOT
    BOOT --> IDLE : Initialize
    
    state IDLE {
        [*] --> Monitoring
        Monitoring --> FAH_ACTIVE : Research threshold met
        FAH_ACTIVE --> IDLE : Research yields or disabled
        Monitoring --> PromptWait : Awaiting input
    }
    
    PromptWait --> INTERRUPT_WAIT : Prompt received
    INTERRUPT_WAIT --> VRAM_PURGE : Start handoff
    VRAM_PURGE --> INFERENCE : Hardware ready
    INFERENCE --> RAG_EVAL : Semantic routing active
    RAG_EVAL --> COOLDOWN : LLM complete
    COOLDOWN --> IDLE : Reset
    
    %% Failure intersections
    state "VRAM Watchdog" as Watchdog
    Watchdog --> IDLE : Normal (VRAM safe)
    Watchdog --> PANIC : Critical VRAM & not in {INFERENCE, FAH_ACTIVE}
    
    state "RAG Monitor" as RAGMon
    RAGMon --> IDLE_Router : Normal latency
    RAGMon --> ThrottleActive : High latency detected
    
    %% Panic recovery
    PANIC --> COOLDOWN : Safe transition via FSM
    COOLDOWN --> IDLE : Full recovery
    
    %% Throttling recovery
    ThrottleActive --> IDLE_Router : Latency normalized
```

### Properties

1. A failure in one subsystem (VRAM or retrieval) does not crash the kernel.
2. RAG throttling cuts load and keeps retrieval working.
3. Failure paths pass through `COOLDOWN` to `IDLE`, which resets state.
4. Events are logged through GhostLogger and the telemetry endpoints.