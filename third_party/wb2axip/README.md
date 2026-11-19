# `axi_addr.v`: WB2AXIP, as vendored in CHIPS Alliance Caliptra RTL

**Nothing from this project is redistributed in this repository.** This notice
attributes the origin of the derived `axi_addr` records in
[`data/oss_kill_regions.json`](../../data/oss_kill_regions.json); see
[`third_party/README.md`](../README.md) for what those records contain.

- **Upstream module:** `axi_addr` (file `axi_addr.v`), the AXI next-address
  calculator from the WB2AXIP project ("WB2AXIPSP: bus bridges and other odds
  and ends") by Dan Gisselquist, Gisselquist Technology, LLC.
- **Original project:** <https://github.com/ZipCPU/wb2axip> (file
  `rtl/axi_addr.v`).
- **Copy analyzed:** the copy vendored in CHIPS Alliance Caliptra RTL,
  <https://github.com/chipsalliance/caliptra-rtl> (file
  `src/axi/rtl/axi_addr.v`) at release `v2.0`; the file is byte-identical in
  release `v2.1.2`. Its header records one Caliptra modification: it reverts
  the `default_nettype` assignment at the end of the file.
- **Upstream copyright notice:** "Copyright (C) 2019-2024, Gisselquist
  Technology, LLC".
- **Upstream license:** Apache License, Version 2.0,
  <https://www.apache.org/licenses/LICENSE-2.0>. The Caliptra RTL repository
  is also distributed under the Apache License, Version 2.0
  (<https://github.com/chipsalliance/caliptra-rtl/blob/main/LICENSE>).
