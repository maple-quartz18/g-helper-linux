using GHelper.Linux.I18n;

namespace GHelper.Linux.Platform.Linux;

public sealed partial class RyzenSmu
{
    internal readonly record struct Limits(float Spl, float Sppt, float Fppt, float? ApuSlow = null);

    internal sealed record PowerReport(Limits Request, uint? SplStatus = null,
        uint? FastStatus = null, uint? SlowStatus = null, Limits? First = null,
        Limits? Latest = null, long SentAt = 0, long SampleMs = 0, int Samples = 0,
        int SplHits = 0, int SpptHits = 0, int FpptHits = 0, string? Error = null,
        uint? ApuSlowStatus = null, int ApuSlowHits = 0);

    internal const int MinPowerWatts = 1;
    internal const int MaxPowerWatts = 120;
    internal static bool ValidWatts(int watts) => watts is >= MinPowerWatts and <= MaxPowerWatts;

    // Process-wide: device re-detection must not silently clear a failed transaction.
    private static bool _mailboxFault;
    internal static bool PowerWritesAvailable => !_mailboxFault && !RyzenPower.Shared.TimedOut;
    internal bool Z13PowerTransportReady => Capabilities?.ZensmuDkms != true || Z13PowerMailbox.IsAvailable;

    private static Limits ReadZ13Limits()
    {
        var table = ReadSysfsBytes(DriverPath + "/pm_table", Z13PowerTable.Size);
        var h = Z13PowerTable.Decode(table);
        return new Limits(h.Spl, h.Sppt, h.Fppt, h.ApuSlow);
    }

    internal static Limits? SampleZ13Limits() => RyzenPower.WithSmuLock<Limits?>(() =>
    {
        lock (_smuLock)
        {
            if (_mailboxFault || !RyzenPower.ManualZ13)
                return null;
            try
            {
                if (BitConverter.ToUInt32(ReadSysfsBytes(DriverPath + "/pm_table_version", 4)) != Z13PowerTable.Version ||
                    BitConverter.ToUInt64(ReadSysfsBytes(DriverPath + "/pm_table_size", 8)) != Z13PowerTable.Size)
                    return null;
                return ReadZ13Limits();
            }
            catch (Exception ex)
            {
                Helpers.Logger.WriteLine("Z13 PM read failed", ex);
                return null;
            }
        }
    });

    internal PowerReport ApplyZ13Power(int sustained, int fast, int slow, int? apuSlow = null) =>
        Cli.ControlHost.Client
            ? System.Text.Json.JsonSerializer.Deserialize(Cli.ControlHost.Require(apuSlow is int apu
                ? ["ppt", sustained.ToString(), fast.ToString(), slow.ToString(), apu.ToString()]
                : ["ppt", sustained.ToString(), fast.ToString(), slow.ToString()]),
                Cli.WireJson.Default.PowerReport)!
            : SendPower(sustained, fast, slow, false, profileApuSlow: apuSlow);

    internal PowerReport ApplyFppt(int watts) => SendPower(0, watts, 0, true);
    internal PowerReport ApplyApuSlow(int watts) => SendPower(0, watts, 0, false, apuOnly: true);
    internal PowerReport ApplySppt(int watts) => SendPower(0, watts, 0, false, slowOnly: true);

    private PowerReport SendPower(int sustained, int fast, int slow, bool fastOnly, bool apuOnly = false,
        int? profileApuSlow = null, bool slowOnly = false)
    {
        var report = new PowerReport(new Limits(sustained, slow, fast, profileApuSlow));
        return RyzenPower.WithSmuLock(() =>
        {
            lock (_smuLock)
            {
                if (_mailboxFault)
                    return report with { Error = Labels.Get("z13_power_fault") };
                if (!Z13PowerTransportReady)
                    return report with { Error = "Z13 atomic MP1 helper unavailable; update the G-Helper system files." };
                if (!RyzenPower.ManualZ13 || !IsAvailable || _codename != CODENAME_STRIX_HALO ||
                    CmdPath != Mp1CmdPath || !IsWritable(Mp1CmdPath) || !IsWritable(SmuArgsPath) ||
                    !int.TryParse(SysfsHelper.ReadAttribute(CodenamePath), out int cpu) || cpu != CODENAME_STRIX_HALO ||
                    !uint.TryParse(SysfsHelper.ReadAttribute("/sys/module/ryzen_smu/parameters/smu_timeout_attempts"), out uint attempts) ||
                    attempts == 0)
                    return report with { Error = Labels.Get("not_available_short") };

                if (!ValidWatts(fast) || (profileApuSlow.HasValue && !ValidWatts(profileApuSlow.Value)) ||
                    (!fastOnly && !apuOnly && !slowOnly && (!ValidWatts(sustained) || !ValidWatts(slow) ||
                    sustained > slow || slow > fast)))
                    return report with { Error = Labels.Get("failed") + $" ({MinPowerWatts}–{MaxPowerWatts} W, SPL ≤ SPPT ≤ FPPT)" };

                try
                {
                    if (BitConverter.ToUInt32(ReadSysfsBytes(DriverPath + "/pm_table_version", 4)) != Z13PowerTable.Version ||
                        BitConverter.ToUInt64(ReadSysfsBytes(DriverPath + "/pm_table_size", 8)) != Z13PowerTable.Size)
                        return report with { Error = Labels.Get("not_available_short") };

                    var previous = ReadZ13Limits();
                    Helpers.Logger.WriteLine($"Z13 before MP1: SPL={previous.Spl} FPPT={previous.Fppt} SPPT={previous.Sppt}");

                    if (fastOnly)
                    {
                        report = report with { Request = previous with { Fppt = fast } };
                        if (fast + 0.01f < previous.Sppt)
                            return report with { Error = $"FPPT below current Slow PPT ({previous.Sppt} W)" };
                    }
                    if (slowOnly)
                    {
                        report = report with { Request = previous with { Sppt = fast } };
                        if (fast > previous.Fppt + 0.01f)
                            return report with { Error = $"Slow PPT above current Fast PPT ({previous.Fppt} W)" };
                    }
                    if (apuOnly || profileApuSlow.HasValue)
                    {
                        if (previous.ApuSlow == null)
                            return report with { Error = "APU Slow limit unavailable" };
                        if (apuOnly)
                            report = report with { Request = previous with { ApuSlow = fast } };
                    }
                    // The driver bounds the idle and response polls in smu_send_command.
                    // No helper process, raw SMN writes, EC fallback or retry.
                    var operation = slowOnly ? Z13PowerCommands.Operation.Slow :
                        apuOnly ? Z13PowerCommands.Operation.ApuSlow :
                        fastOnly ? Z13PowerCommands.Operation.Fast : Z13PowerCommands.Operation.Profile;
                    foreach (var (id, watts) in Z13PowerCommands.Plan(operation, sustained, fast, slow, profileApuSlow))
                    {
                        Helpers.Logger.WriteLine($"Z13 MP1 request 0x{id:X2} {watts} W");
                        long start = Environment.TickCount64;
                        uint milliwatts = checked((uint)watts * 1000);
                        bool atomic = Capabilities?.ZensmuDkms == true;
                        var (status, response) = atomic
                            ? Z13PowerMailbox.Send(id, milliwatts)
                            : SendRsmuCommandRaw(id, milliwatts);
                        long elapsed = Environment.TickCount64 - start;
                        Helpers.Logger.WriteLine($"Z13 MP1 response 0x{id:X2} status=0x{status:X2} elapsed={elapsed}ms");
                        report = id switch
                        {
                            0x14 => report with { SplStatus = status },
                            0x15 => report with { FastStatus = status },
                            0x23 => report with { ApuSlowStatus = status },
                            _ => report with { SlowStatus = status }
                        };
                        if (status != SMU_RETURN_OK || response == null || elapsed >= (atomic ? 10000 : 200))
                        {
                            _mailboxFault = true;
                            return report with { Error = Labels.Get("z13_power_fault") };
                        }
                    }

                    report = report with { SentAt = Environment.TickCount64 };
                    Thread.Sleep(250);
                    var first = ReadZ13Limits();
                    Helpers.Logger.WriteLine($"Z13 PM +250ms: {first}");
                    return report with { First = first };
                }
                catch (Exception ex)
                {
                    _mailboxFault = true;
                    Helpers.Logger.WriteLine("Z13 MP1 transaction stopped; hardware state unknown", ex);
                    return report with { Error = Labels.Get("z13_power_fault") };
                }
            }
        });
    }
}
