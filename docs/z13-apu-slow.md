# Z13 APU Slow limit

The Strix Halo 0x64020c / 3664-byte compatibility table contains the following
little-endian float32 fields in watts:

| Offset | Field |
|---|---|
| 0x000 / 0x004 | STAPM limit / value |
| 0x008 / 0x00c | Fast PPT limit / value |
| 0x010 / 0x014 | Slow PPT limit / value |
| 0x018 / 0x01c | APU Slow limit / value |

MP1 0x23 takes a milliwatt request. A successful firmware response alone does
not establish that the requested limit remains active. The Z13 panel reports
the request, firmware response, first readback and subsequent samples at
1, 5, 15, 30 and 60 seconds. A zero value at 0x01c has been observed on this
machine; it does not establish actual APU power. The separate hwmon power
sensor is reported independently.

## Use

In Fans + Power, select **Include APU Slow (MP1 0x23)** to include the fourth
request in Apply. Leaving it unchecked preserves the current APU Slow limit.
The selected value is saved as a mode draft after all five samples match.
Applying limits remains manual. A profile change can reset firmware limits.

The CLI also supports `ghelper --apu-slow status` and
`ghelper --apu-slow W` for a standalone request. The write changes only
0x23. Inspect `ghelper --power-status` for the command status and observed
limits over time. A successful CLI exit verifies the first readback only.
The development CLI also supports `ghelper --sppt status` and
`ghelper --sppt W` for an independent Slow PPT (MP1 0x16) request.
It rejects values above the current Fast PPT limit.
Append `--once` to either `--sppt W` or `--apu-slow W` to skip the
background 1–60 second observation. The command still reads the table
before the write and once after 250 ms. Its result is printed directly and
does not replace the background power report.

## Transport and validation

On zensmu 0.4.2 the restricted GPU helper uses the privileged
RYZEN_SMU_TRANSACTION ioctl with kind MP1. The helper checks the board,
codename, opcode and watt range. The service serializes its own requests.
The ioctl serializes transactions in the driver. Other tools using separate
sysfs mailbox operations may still interfere, so avoid running them alongside
G-Helper power writes. Legacy gfxco4 uses the existing sysfs path.

The BIOS 311 static trace and historical 70 → 69 → 70 W experiment are
documented in the SMU audit workspace. The internal firmware-to-PM export
copy chain has not been fully established. A limit matching the request
does not prove that it is the active bottleneck under a particular workload.
To validate that, compare actual APU power and throttle residency under the
same load before and after a single-limit change.
