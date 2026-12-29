using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Serialization;
using GHelper.Linux.Fan;
using GHelper.Linux.Helpers;
using GHelper.Linux.Mode;
using GHelper.Linux.Platform;
using GHelper.Linux.Platform.Linux;

namespace GHelper.Linux.Cli;

[JsonSerializable(typeof(RyzenSmu.PowerReport))]
[JsonSerializable(typeof(CurveOptimizerApplyResult))]
[JsonSerializable(typeof(ControlHost.PowerStatus))]
[JsonSerializable(typeof(AsusZ13Spl.Report))]
internal partial class WireJson : JsonSerializerContext { }

internal static class ControlHost
{
    private static readonly Z13CpuPolicy Cpu = new();
    private static readonly object Gate = new();
    private static RyzenSmu.PowerReport? _lastPower;
    private static AsusZ13Spl.Report? _lastAsusSpl;
    private static RyzenSmu.Limits? _currentLimits;
    private static long? _currentLimitsUnixMs;
    private static long _powerGeneration;
    internal sealed record PowerStatus(RyzenSmu.PowerReport? Report, AsusZ13Spl.Report? AsusSpl, RyzenSmu.Limits? CurrentLimits,
        long? CurrentLimitsUnixMs, float? ApuPowerW, string PowerSource);
    internal static bool Server { get; private set; }
    internal static bool Client => !Server && File.Exists(Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
        ".config/systemd/user/default.target.wants/ghelper-control.service"));

    internal static (int Exit,string Text) Call(params string[] args) =>
        CommandIpc.Call(args, TimeSpan.FromSeconds(15), CommandIpc.ControlPath)
        ?? (69,"G-Helper control service unavailable. Check systemctl --user status ghelper-control.");

    internal static string Require(params string[] args)
    {
        var r=Call(args);
        if (r.Exit==0 && args is ["--igpu-margin",_] && CommandIpc.IsListening())
            CommandIpc.TrySend("refresh-co");
        if (r.Exit!=0) throw new IOException(r.Text);
        return r.Text;
    }

    internal static int? Dispatch(string[] args)
    {
        if (args is ["--daemon"]) return Run();
        if (!Client)
            return args is ["--control-status"] or ["--power-status"] or ["--power-refresh"] ? PrintUnavailable() : null;
        bool mode = args is ["--mode", "turbo" or "balanced" or "silent" or "list" or "0" or "1" or "2"];
        if (mode && CommandIpc.IsListening()) return null;
        if (!(mode || FanCli.Matches(args) || IgpuCli.Matches(args) ||
              args is ["--control-status"] or ["--power-status"] or ["--power-refresh"] or ["--cpu-policy"] or ["--cpu-policy","sync"] || args is ["--cpu-boost",_] or ["--co-persist",_])) return null;
        if (CommandIpc.EncodeCall(args)==null) return 64;
        var r=Call(args);
        if (r.Exit==0 && args is ["--igpu-margin",_] && CommandIpc.IsListening())
            CommandIpc.TrySend("refresh-co");
        (r.Exit==0 ? Console.Out:Console.Error).WriteLine(r.Text.TrimEnd());
        return r.Exit;
    }

    private static int PrintUnavailable()
    {
        Console.Error.WriteLine("G-Helper control service is not enabled.");
        return 69;
    }

    private static string Status() =>
        $"daemon_pid={Environment.ProcessId} profile={App.Power!.GetPlatformProfile()} boost={(App.Power.GetCpuBoost()?1:0)} " +
        $"gpu={Z13Clocks.Find()?.ReadState().Mode} rpm_target={ManualFanService.Target} {Cpu.Report}";

    private static void RestorePersistentIgpuCo(string reason)
    {
        if (AppConfig.Get("igpu_co_persist_enabled", 0) != 1) return;
        int offset = AppConfig.Get("igpu_co_persist_offset", 0);
        if (offset is < -30 or > 0 || App.Smu?.IsIGpuSupported != true)
        {
            Logger.WriteLine($"Persistent iGPU CO unavailable at {reason}");
            return;
        }
        var result = App.Smu.Apply(offset);
        Logger.WriteLine($"Persistent iGPU CO {reason}: request={offset} status={result.Status} readback={result.ReadbackOffset}");
    }

    private static string PowerStatusJson() => JsonSerializer.Serialize(new PowerStatus(
        _lastPower, _lastAsusSpl, _currentLimits, _currentLimitsUnixMs,
        Gpu.AMD.LinuxAmdGpuMetrics.GetIgpuPowerWatts(), "amdgpu hwmon power1_average"),
        WireJson.Default.PowerStatus);

    private static void InvalidatePowerObservation()
    {
        _powerGeneration++;
        if (_lastPower is { Samples: < 5, Error: null } report)
            _lastPower = report with { Error = "Observation cancelled by a profile change" };
    }

    private static void TrackPower(RyzenSmu.PowerReport report)
    {
        long generation = ++_powerGeneration;
        _lastPower = report;
        if (report.First is { } first)
        {
            _currentLimits = first;
            _currentLimitsUnixMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        }
        if (report.Error != null || report.First == null) return;
        _ = ObservePowerAsync(generation, report);
    }

    internal static RyzenSmu.PowerReport AddPowerSample(RyzenSmu.PowerReport report, RyzenSmu.Limits value, long elapsed)
    {
        static int Hit(float actual, float target) => Math.Abs(actual - target) < .1f ? 1 : 0;
        return report with { Latest = value, SampleMs = elapsed, Samples = report.Samples + 1,
            SplHits = report.SplHits + Hit(value.Spl, report.Request.Spl),
            SpptHits = report.SpptHits + Hit(value.Sppt, report.Request.Sppt),
            FpptHits = report.FpptHits + Hit(value.Fppt, report.Request.Fppt),
            ApuSlowHits = report.ApuSlowHits + (report.ApuSlowStatus == 1 &&
                value.ApuSlow is float actual && report.Request.ApuSlow is float target ? Hit(actual, target) : 0) };
    }

    private static async Task ObservePowerAsync(long generation, RyzenSmu.PowerReport report)
    {
        try
        {
            foreach (int seconds in new[] { 1, 5, 15, 30, 60 })
            {
                long wait = report.SentAt + seconds * 1000L - Environment.TickCount64;
                if (wait > 0) await Task.Delay((int)wait).ConfigureAwait(false);
                lock (Gate)
                {
                    if (generation != _powerGeneration) return;
                    long elapsed = Environment.TickCount64 - report.SentAt;
                    if (elapsed > seconds * 1000L + 1500 || RyzenSmu.SampleZ13Limits() is not { } value)
                    {
                        _lastPower = report with { Error = "Power observation incomplete" };
                        return;
                    }
                    report = AddPowerSample(report, value, elapsed);
                    _lastPower = report;
                    _currentLimits = value;
                    _currentLimitsUnixMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                }
            }
        }
        catch (Exception ex)
        {
            Helpers.Logger.WriteLine("Power observation failed", ex);
            lock (Gate)
                if (generation == _powerGeneration)
                    _lastPower = report with { Error = "Power observation failed: " + ex.Message };
        }
    }

    private static void ApplyProfile(int mode)
    {
        int b=Modes.GetBase(mode);
        if (b is <0 or >2) throw new ArgumentException("Unknown mode");
        string p=AppConfig.GetString($"platform_profile_{b}") ?? new[]{"balanced","performance","low-power"}[b];
        if (App.Power!.GetPlatformProfile()!=p && !(p=="low-power" && App.Power.GetPlatformProfile()=="quiet"))
        {
            App.Wmi!.SetThrottleThermalPolicy(b);
            App.Power.SetPlatformProfile(p);
        }
        int boost=AppConfig.Get($"auto_boost_{mode}",0);
        App.Power.SetCpuBoost(boost==1);
        Cpu.Sync(AppConfig.GetString($"epp_{b}"),reset:true);
        var actual=App.Power.GetPlatformProfile();
        if ((actual!=p && !(p=="low-power" && actual=="quiet")) || App.Power.GetCpuBoost()!=(boost==1))
            throw new IOException("Profile or boost readback mismatch: "+Status());
    }

    private static (int,string) Handle(IReadOnlyList<string> a)
    {
        lock (Gate)
        try
        {
            var smu=App.Smu!;
            if (IgpuCli.Matches(a))
            {
                var r=IgpuCli.Execute(a,smu);
                return (r.Exit,r.Text);
            }
            if (FanCli.Matches(a)) return FanCli.Execute(a);
            switch (a)
            {
                case ["--co-persist", "status"]:
                    return (0, $"enabled={AppConfig.Get("igpu_co_persist_enabled", 0)} offset={AppConfig.Get("igpu_co_persist_offset", 0)}");
                case ["--co-persist", "off"]:
                    AppConfig.Set("igpu_co_persist_enabled", 0);
                    AppConfig.Flush();
                    return (0, "Persistent iGPU CO disabled");
                case ["--co-persist", var raw] when int.TryParse(raw, out int persistent) && persistent is >= -30 and <= 0:
                    var applied = smu.Apply(persistent);
                    if (!applied.Accepted)
                        return (1, JsonSerializer.Serialize(applied, WireJson.Default.CurveOptimizerApplyResult));
                    AppConfig.Set("igpu_co_persist_offset", persistent);
                    AppConfig.Set("igpu_co_persist_enabled", 1);
                    AppConfig.Flush();
                    return (0, JsonSerializer.Serialize(applied, WireJson.Default.CurveOptimizerApplyResult));
                case ["--control-status"]:
                    Cpu.Sync(inspect:true);
                    return (0,Status());
                case ["--power-refresh"]:
                    if (RyzenSmu.SampleZ13Limits() is not { } limits)
                        return (1,"PM Table limits unavailable");
                    _currentLimits = limits;
                    _currentLimitsUnixMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    return (0,PowerStatusJson());
                case ["--power-status"]:
                    return (0,PowerStatusJson());
                case ["asus-spl",var raw] when int.TryParse(raw, out int watts):
                    _lastAsusSpl = AsusZ13Spl.Request(watts);
                    return (_lastAsusSpl.Error == null ? 0 : 1,
                        JsonSerializer.Serialize(_lastAsusSpl, WireJson.Default.Report));
                case ["--cpu-policy"]:
                    return (Cpu.Sync(inspect:true)?0:1,Cpu.Report);
                case ["--cpu-policy","sync"]:
                    return (Cpu.Sync()?0:1,Cpu.Report);
                case ["epp",var epp]:
                    if (!CpuEpp.GetChoices().Contains(epp) || epp=="custom") return (64,"Invalid EPP");
                    return (Cpu.Sync(epp)?0:1,Cpu.Report);
                case ["--mode","list"]: return (0,"balanced turbo silent\n"+Status());
                case ["--mode",var name]:
                    int mode=name switch { "balanced" or "0"=>0,"turbo" or "1"=>1,"silent" or "2"=>2,_=>-1 };
                    if(mode<0) return (64,"Invalid mode");
                    InvalidatePowerObservation();
                    AppConfig.ReloadControl();
                    ApplyProfile(mode);
                    Modes.SetCurrent(mode);
                    AppConfig.Flush();
                    return (0,Status());
                case ["--cpu-boost","on" or "off"]:
                    bool on=a[1]=="on";
                    App.Power!.SetCpuBoost(on);
                    return (App.Power.GetCpuBoost()==on?0:1,Status());
                case ["profile",var profile] when profile is "performance" or "balanced" or "low-power" or "quiet":
                    InvalidatePowerObservation();
                    App.Power!.SetPlatformProfile(profile);
                    Cpu.Sync(reset:true);
                    return (0,Status());
                case ["thermal",var policy] when policy is "0" or "1" or "2":
                    InvalidatePowerObservation();
                    App.Wmi!.SetThrottleThermalPolicy(int.Parse(policy));
                    return (0,"OK");
                case ["co-read"]: return (0,smu.ReadIgpuMargin()?.ToString() ?? "unknown");
                case ["co-write",var co] when int.TryParse(co,out var n) && n is >=-30 and <=0:
                    return (0,JsonSerializer.Serialize(smu.Apply(n),WireJson.Default.CurveOptimizerApplyResult));
                case ["cpu-co",var offset] when int.TryParse(offset,out var cpu):
                    return (smu.SetCoAll(cpu)?0:1,"CPU CO");
                case ["ppt",var sustained,var fast,var slow, ..] when a.Count <= 5:
                    var report=RyzenPower.WithSmuLock(() =>
                    {
                        int spl = int.Parse(sustained), fppt = int.Parse(fast), sppt = int.Parse(slow);
                        int? apu = a.Count == 5 ? int.Parse(a[4]) : null;
                        if (!RyzenSmu.ValidWatts(spl) || !RyzenSmu.ValidWatts(fppt) || !RyzenSmu.ValidWatts(sppt) ||
                            (apu.HasValue && !RyzenSmu.ValidWatts(apu.Value)) || spl > sppt || sppt > fppt)
                            throw new ArgumentException("Expected SPL <= SPPT <= FPPT");
                        if (!smu.Z13PowerTransportReady)
                            return new RyzenSmu.PowerReport(new(spl, sppt, fppt, apu),
                                Error: "Z13 atomic MP1 helper unavailable; update the G-Helper system files.");
                        _lastAsusSpl = AsusZ13Spl.Request(spl);
                        if (_lastAsusSpl.Error != null)
                            return new RyzenSmu.PowerReport(new(spl, sppt, fppt), Error: _lastAsusSpl.Error);
                        return smu.ApplyZ13Power(spl, fppt, sppt, apu);
                    });
                    TrackPower(report);
                    return (report.Error == null ? 0 : 1,JsonSerializer.Serialize(report,WireJson.Default.PowerReport));
                case ["curve",var index,var payload] when index is "0" or "1" or "2":
                    int fan=int.Parse(index);
                    if (payload=="reset") App.Wmi!.ResetFanCurveToDefaults(fan);
                    else if (payload=="disable") App.Wmi!.DisableFanCurve(fan);
                    else if(payload.Length==32) App.Wmi!.SetFanCurve(fan,Convert.FromHexString(payload));
                    else return (64,"Invalid curve");
                    return (0,"OK");
                case ["fan-sync"]:
                    AppConfig.ReloadControl();
                    ManualFanService.Sync();
                    return (0,ManualFanService.Running?"1":"0");
                case ["fan-mode"]:return (0,ManualFanService.RpmMode);
                case ["fan-stop"]: ManualFanService.Stop();return (0,"OK");
                default:return (64,"Invalid control command");
            }
        }
        catch(Exception ex) { return (1,ex.Message); }
    }

    private static int Run()
    {
        if (!RyzenPower.ManualZ13 || string.IsNullOrEmpty(Environment.GetEnvironmentVariable("XDG_RUNTIME_DIR"))) return 3;
        using var lease=InstanceLock.Take(CommandIpc.ControlPath+".lock",TimeSpan.Zero);
        if(lease==null) return 2;
        Server=true;
        CommandIpc.ControlServer=true;
        using var done=new ManualResetEventSlim();
        using var signal=PosixSignalRegistration.Create(PosixSignal.SIGTERM,c=>{c.Cancel=true;done.Set();});
        for(int i=0;i<45;i++)
        {
            if (Z13Clocks.Find()!=null && (File.Exists("/sys/kernel/ryzen_smu_drv/igpu_margin") || File.Exists("/dev/ryzen_smu")) &&
                File.Exists("/sys/devices/system/cpu/cpufreq/boost")) break;
            Thread.Sleep(1000);
        }
        App.InitControl();
        IgpuCli.PowerApplied = TrackPower;
        if (!App.Smu!.IsAvailable) return 69;
        int mode=ModeSlot.Read();
        if(mode<0) mode=Modes.GetCurrent();
        if (!Modes.Exists(mode)) mode=0;
        ApplyProfile(mode);
        var gpu=Z13Clocks.Find() ?? throw new IOException("Radeon iGPU unavailable");
        if(gpu.ReadState().Mode!="auto") gpu.Apply("auto");
        RestorePersistentIgpuCo("startup");
        Logger.WriteLine("G-Helper control ready: "+Status());
        CommandIpc.StartServer(_=>{},Handle);
        if (!CommandIpc.IsListening()) return 69;
        using (var events = new CpuPolicyEvents(App.Power!.IsOnAcPower, reason =>
        {
            lock (Gate)
            {
                if (done.IsSet) return;
                Cpu.Sync();
                if (reason == "resume") RestorePersistentIgpuCo(reason);
                Logger.WriteLine($"CPU policy event={reason} {Cpu.Report}");
            }
        }))
        {
            events.Start();
            done.Wait();
        }
        CommandIpc.Stop();
        lock(Gate) ManualFanService.Stop();
        return 0;
    }
}
