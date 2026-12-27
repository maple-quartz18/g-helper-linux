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

## Dedicated ASUS SPL request

G-Helper `z13.17` submits the Z13 ASUS SPL request through
`asus-armoury/ppt_pl1_spl/current_value` before the three MP1 requests.
The existing control daemon serializes the operations under its shared SMU
lock. Other ASUS PPT writes remain disabled for the Z13. The backend stops the
MP1 sequence if the ASUS write fails or its cached value differs.

On Z13, a standalone 80 W ASUS request produced a kernel probe entry for
device `0x1200A3`, value `80`, function result `0` and WMI result `1`.
The ASUS cache read 80 W. The subsequent PM snapshot reported STAPM limit
80 W, STAPM value 12.5 W, Fast and Slow limits 80 W, and APU Slow limit
70 W. ACPI `A032` trace output was unavailable in that capture. The internal
SMU opcode was therefore not directly observed. The measurement covers one
snapshot about two seconds after the request.

The `--power-status` JSON includes the last ASUS request and cached value,
the MP1 report, the timestamped PM snapshot, and AMDGPU hwmon average power.
`--power-refresh` requests one PM snapshot. The Gamescope frontend displays
these fields separately. The zensmu DKMS CO read uses a read-only transaction
with the driver ABI and leaves write capability subject to existing checks.
