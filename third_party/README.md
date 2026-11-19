# Third-party provenance

This repository ships **no third-party source code**: no RTL, netlists,
testbenches, or other files from the upstream projects listed below are
included.

The only third-party-derived material is
[`data/oss_kill_regions.json`](../data/oss_kill_regions.json). It contains
abstract integer data that the authors computed from mutants of three
open-source RTL modules. Per module, it records the upstream project, file
name, license and line count, and the names, bit offsets and widths of the
fields of a packed stimulus bit-vector; the field names are module port names
or the names of stimulus parameters of the authors' test harness. Per mutant,
it records an identifier, a mutation-operator family and family group, an
analysis status, a cross-validation fold index, a count of fragile cubes, and
a list of `[mask, value]` integer cubes over the packed bit-vector. No
upstream source text is reproduced.

| Data key | Upstream file | Source project (as recorded in the data) | Mutants | Upstream license | Notice |
| --- | --- | --- | --- | --- | --- |
| `axi_addr` | `axi_addr.v` | CHIPS Alliance Caliptra RTL (src/axi/rtl/axi_addr.v), derived from the wb2axip library | 34 | Apache-2.0 | [wb2axip](wb2axip/README.md) |
| `dmac_data_mover` | `data_mover.v` | Analog Devices HDL library axi_dmac, as vendored in the Ettus Research UHD FPGA sources (usrp3/lib/vivado_ipi/axi_dmac) | 47 | Analog Devices BSD-style license (2013 notice); see notice | [analogdevicesinc-hdl](analogdevicesinc-hdl/README.md) |
| `dmac_2d_transfer` | `2d_transfer.v` | Analog Devices HDL library axi_dmac, as vendored in the Ettus Research UHD FPGA sources (usrp3/lib/vivado_ipi/axi_dmac) | 44 | Analog Devices BSD-style license (2013 notice); see notice | [analogdevicesinc-hdl](analogdevicesinc-hdl/README.md) |
