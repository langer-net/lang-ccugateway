# lang-ccugateway
Project for HomeMatic

## Testing against a simulated CCU

[godevccu](https://github.com/SukramJ/godevccu) simulates a HomeMatic CCU
(XML-RPC, JSON-RPC at `/api/homematic.cgi`, and a scenario control API) as a
single static binary. It is not committed: `tools/godevccu` downloads the
pinned release for your OS and architecture into `target/tools/` on first use,
verifies its sha256, and then runs it with your arguments. First use needs
network access; later runs reuse the cached binary.

```sh
tools/godevccu -help      # list all flags
tools/godevccu -mode openccu -xml-rpc-port 2001 -json-rpc-port 8080 \
    -password secret -defaults
```

Tests use the `lang-devccu` fixture, which starts godevccu on system-picked
ports and stops it on drop:

```toml
[dev-dependencies]
lang-devccu.workspace = true
```

```rust
let ccu = lang_devccu::DevCcu::start(&["HmIP-SWSD"])?;
// ccu.xml_rpc(), ccu.json_rpc(), ccu.control() are the bound addresses;
// JSON-RPC logs in with lang_devccu::USERNAME / lang_devccu::PASSWORD.
```

To bump godevccu, edit `VERSION` and the four checksums at the top of
`tools/godevccu`; nothing else pins the version.

## Recording fixtures from a real CCU

`fixtures/ccu3/` holds raw responses from a real CCU3. Parser tests read
them as input. The data is not committed: git ignores everything in
`fixtures/` except `.gitkeep`, because the responses describe a real
household. Record your own copy:

```sh
CCU_HOST=<ccu_ip> CCU_USER=<user> CCU_PASSWORD=<password> tools/record_fixtures.py
```

The recorder needs Python 3.12 or newer and makes read-only calls. It
replaces `fixtures/ccu3/` as a whole, so files for device types that are
gone disappear. A second run against an unchanged CCU changes nothing.

Each interface directory has `listDevices.xml` and, under
`getParamsetDescription/<device type>/`, one file per channel type and
paramset key. `device` stands for the device itself.
`Device.listAllDetail.json` comes from JSON-RPC and needs the login.
Without `CCU_USER` and `CCU_PASSWORD`, the recorder skips it and keeps an
existing file. `CCU_JSON_PORT` sets the web server port and defaults to 80.

The recorder replaces every serial and `RF_ADDRESS` with a fake before it
writes a file. BidCos serials become `FIX0000001` and up, and HmIP serials
become `FEED0000000001` and up. It does not store the mapping. Device
names, the device inventory and firmware versions stay as recorded.

To check a recorded tree offline:

```sh
tools/record_fixtures.py --check
```

The check fails on any serial or `RF_ADDRESS` outside the fake range.
Use `--out <dir>` to record or check another directory.
