# Z13 ASUS SPL readback investigation

The GZ302EA on `7.4.0-6-cachyos-deckify-scx-fair` exposed
`asus-armoury/attributes/ppt_pl1_spl/current_value` as 60 W. A single
3664-byte PM Table read (version `0x64020c`) returned the following values.
These were read without changing power settings.

| Field | Value |
| --- | ---: |
| ASUS current_value | 60 W |
| STAPM limit, offset 0x000 | 78.63 W |
| STAPM value, offset 0x004 | 54.13 W |
| Fast limit, offset 0x008 | 90 W |
| Slow limit, offset 0x010 | 90 W |
| APU Slow limit, offset 0x018 | 70 W |

Disassembly of the installed `asus-armoury.ko` shows that the show callback
selects an AC/DC tunable using `power_supply_is_system_supplied()` and reads
its cached value. The store callback passes device ID `0x1200a3` to
`armoury_attr_uint_store()`, which calls the WMI setter and updates the cache
on success. The cache is not a live SMU limit readback. The legacy
`asus-nb-wmi/ppt_pl1_spl` returned 5, whose meaning remains unverified.

The BIOS 311 ACPI analysis links A3 to ALIB `0x0c` / subcommand `0x2e`, then
MP1 `0x4a`. Firmware analysis associates that command with STT power fields
`0x10490` and `0x10494`. The existing G-Helper MP1 `0x14` path requests STAPM.
The two paths can influence a shared limit calculation, with the complete
runtime export and active policy branch still unverified.

See the [ASUS driver patch](https://lkml.iu.edu/2510.3/06692.html) for the
cached tunable design. A single observation cannot establish which path
caused a prior 80 W request to read back below target.
