# web_search (bundled plugin, beta)

This plugin gives the model two tools:

- `web_search(query, n=5)` returns numbered results (title, URL, snippet).
- `web_fetch(url)` fetches a public http/https page and returns its readable text, with scripts, styles, navigation and footers stripped, capped at about 6000 characters.

It is off by default. It runs only when `web.enabled` is on and you have approved the plugin in the Extensions tab. It runs in the plugin sandbox with network access and no file access. If agent-wire is installed in `tools/agent-wire`, the web tools run through it instead of this plugin.

## Privacy

Using these tools sends data off your machine:

- Search queries go to DuckDuckGo (`html.duckduckgo.com`). If `web.searxng_url` is set, they go to your own SearXNG instance and nothing goes to DuckDuckGo.
- `web_fetch` connects directly to the site the model asks for.

`web_fetch` refuses localhost, private LAN ranges (10.x, 172.16-31.x, 192.168.x), link-local and other reserved addresses, including when a redirect leads there.

## Limitations

- DuckDuckGo's HTML page is not an API. A layout change or an anti-bot page can make searches return nothing. For a stable backend, point `web.searxng_url` at a SearXNG instance with the JSON format enabled.
- System proxy settings are not used.
