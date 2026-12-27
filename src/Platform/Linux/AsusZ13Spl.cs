namespace GHelper.Linux.Platform.Linux;

/// <summary>ASUS Armoury SPL request for the Z13. Called under the shared SMU lock.</summary>
internal static class AsusZ13Spl
{
    internal sealed record Report(int RequestW, bool Accepted, int? CachedW, string? Error);
    private const string Root = "/sys/class/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl";

    internal static Report Request(int watts) => RyzenPower.WithSmuLock(() =>
    {
        string path(string name) => SysfsHelper.HostPath(Path.Combine(Root, name));
        int? read(string name) => int.TryParse(SysfsHelper.ReadAttribute(path(name)), out int value) ? value : null;
        int? cached = read("current_value");
        if (!RyzenPower.ManualZ13)
            return new Report(watts, false, cached, "Z13 not detected");
        if (!RyzenSmu.PowerWritesAvailable)
            return new Report(watts, false, cached, "SMU mailbox fault; power write stopped");
        int? min = read("min_value"), max = read("max_value");
        if (min == null || max == null || watts < min || watts > max)
            return new Report(watts, false, cached, "ASUS SPL unavailable or outside driver range");
        bool accepted = SysfsHelper.WriteInt(path("current_value"), watts);
        cached = read("current_value");
        string? error = !accepted ? "ASUS WMI write failed" : cached != watts ? "ASUS cache mismatch" : null;
        Helpers.Logger.WriteLine($"Z13 ASUS SPL request={watts}W accepted={accepted} cache={cached?.ToString() ?? "unknown"} error={error ?? "none"}");
        return new Report(watts, accepted, cached, error);
    });
}
