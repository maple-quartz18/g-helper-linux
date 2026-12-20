using GHelper.Linux.I18n;

namespace GHelper.Linux.Platform.Linux;

public sealed partial class RyzenSmu
{
    internal const int MinPowerWatts = 1;
    internal const int MaxPowerWatts = 120;
    internal static bool ValidWatts(int watts) => watts is >= MinPowerWatts and <= MaxPowerWatts;

    // Process-wide: device re-detection must not silently clear a failed transaction.
    private static bool _mailboxFault;

    private static (float Sustained, float Fast, float Slow) ReadZ13Limits()
    {
        var table = ReadSysfsBytes(DriverPath + "/pm_table", 3664);
        if (table.Length != 3664)
            throw new IOException($"Short PM table: {table.Length}");
        float a = BitConverter.ToSingle(table, 0);
        float b = BitConverter.ToSingle(table, 8);
        float c = BitConverter.ToSingle(table, 16);
        if (!float.IsFinite(a) || !float.IsFinite(b) || !float.IsFinite(c) || a <= 0 || b <= 0 || c <= 0)
            throw new IOException("Invalid PM power limits");
        return (a, b, c);
    }

    internal string ApplyZ13Power(int sustained, int fast, int slow)
    {
        return RyzenPower.WithSmuLock(() =>
        {
            lock (_smuLock)
            {
                if (_mailboxFault)
                    return Labels.Get("z13_power_fault");
                if (!RyzenPower.ManualZ13 || !IsAvailable || _codename != CODENAME_STRIX_HALO ||
                    CmdPath != Mp1CmdPath || !IsWritable(Mp1CmdPath) || !IsWritable(SmuArgsPath) ||
                    !int.TryParse(SysfsHelper.ReadAttribute(CodenamePath), out int cpu) || cpu != CODENAME_STRIX_HALO ||
                    !uint.TryParse(SysfsHelper.ReadAttribute("/sys/module/ryzen_smu/parameters/smu_timeout_attempts"), out uint attempts) ||
                    attempts == 0)
                    return Labels.Get("not_available_short");

                if (!ValidWatts(sustained) || !ValidWatts(slow) || !ValidWatts(fast) ||
                    sustained > slow || slow > fast)
                    return Labels.Get("failed") + $" ({MinPowerWatts}–{MaxPowerWatts} W, SPL ≤ SPPT ≤ FPPT)";

                try
                {
                    if (BitConverter.ToUInt32(ReadSysfsBytes(DriverPath + "/pm_table_version", 4)) != 0x64020c ||
                        BitConverter.ToUInt64(ReadSysfsBytes(DriverPath + "/pm_table_size", 8)) != 3664)
                        return Labels.Get("not_available_short");

                    var previous = ReadZ13Limits();
                    Helpers.Logger.WriteLine($"Z13 before MP1: SPL={previous.Sustained} FPPT={previous.Fast} SPPT={previous.Slow}");

                    // The driver bounds the idle and response polls in smu_send_command.
                    // No helper process, raw SMN writes, EC fallback or retry.
                    foreach (var (id, watts) in new[] { (0x14u, sustained), (0x15u, fast), (0x16u, slow) })
                    {
                        Helpers.Logger.WriteLine($"Z13 MP1 request 0x{id:X2} {watts} W");
                        long start = Environment.TickCount64;
                        var (status, response) = SendRsmuCommandRaw(id, checked((uint)watts * 1000));
                        long elapsed = Environment.TickCount64 - start;
                        Helpers.Logger.WriteLine($"Z13 MP1 response 0x{id:X2} status=0x{status:X2} elapsed={elapsed}ms");
                        if (status != SMU_RETURN_OK || response == null || elapsed >= 200)
                        {
                            _mailboxFault = true;
                            return $"{Labels.Get("z13_power_fault")} (0x{id:X2}, 0x{status:X2})";
                        }
                    }

                    // One post-write sample, while the command lock is still held.
                    Thread.Sleep(250);
                    var (a, b, c) = ReadZ13Limits();
                    bool match = Math.Abs(a - sustained) < 0.1f && Math.Abs(b - fast) < 0.1f &&
                                 Math.Abs(c - slow) < 0.1f;
                    string result = Labels.Get(match ? "z13_power_matched" : "z13_power_different")
                        + $" · SPL {a:F1} W / SPPT {c:F1} W / FPPT {b:F1} W";
                    Helpers.Logger.WriteLine($"Z13 PM +250ms: {result}");
                    if (match)
                    {
                        Helpers.AppConfig.SetMode("limit_slow", sustained);
                        Helpers.AppConfig.SetMode("limit_fast", slow);
                        Helpers.AppConfig.SetMode("limit_fppt", fast);
                    }
                    return result;
                }
                catch (Exception ex)
                {
                    _mailboxFault = true;
                    Helpers.Logger.WriteLine("Z13 MP1 transaction stopped; hardware state unknown", ex);
                    return Labels.Get("z13_power_fault");
                }
            }
        });
    }
}
