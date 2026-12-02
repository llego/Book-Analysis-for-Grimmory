# Grimmory Book Analysis Companion

A self-hosted companion app for analyzing books from a Grimmory library. The
target is unencrypted EPUB analysis, with persistent results, Grimmory metadata,
a cross-book lemma index, and author comparisons using MATTR.

This fork currently contains its original Gutenberg-oriented analyzer and UI;
the Grimmory integration is planned. See [DESIGN.md](DESIGN.md) for scope and
architecture.

## Development

Enter the Nix development shell, install the locked Python dependencies, and
start the web UI:

```bash
nix develop
uv sync
uv run main.py --server --host 0.0.0.0 --port 8455
```

From a device on your local network, open
`http://<server-hostname-or-lan-ip>:8455`. Allow the port through the host
firewall for trusted LAN clients only.

Run tests with:

```bash
uv run pytest tests/ -v
```

## Project constraints

- Grimmory integration is read-only; never modify its metadata or library.
- Store companion data separately from Grimmory's database schema.
- Keep credentials out of tracked files.

## License

MIT
