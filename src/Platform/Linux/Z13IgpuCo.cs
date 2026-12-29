namespace GHelper.Linux.Platform.Linux;

internal static class Z13IgpuCo
{
    private static readonly Lazy<bool> HelperAvailable = new(() =>
    {
        var (rc, output, _) = SysfsHelper.RunProcessWithStderr(SysfsHelper.SudoPath,
            ["-n", SysfsHelper.GpuHelperPath, "z13-igpu-co", "probe"], 3000);
        return rc == 0 && output.Trim() == "z13-igpu-co-v1";
    });

    internal static bool Available => File.Exists(SysfsHelper.HostPath("/dev/ryzen_smu")) &&
        SysfsHelper.ReadAttribute(SysfsHelper.HostPath("/sys/class/dmi/id/board_name"))?.Trim() == "GZ302EA" && HelperAvailable.Value;

    internal static (uint status, uint[]? results) Send(uint command, uint arg)
    {
        if (command == 0x20 && arg == 0)
        {
            int? value = SmuReadOnlyTransaction.ReadIgpuMargin(SysfsHelper.HostPath("/dev/ryzen_smu"));
            return value.HasValue ? (1, [unchecked((ushort)(short)value.Value)]) : (0, null);
        }
        int offset = unchecked((short)(arg & 0xffff));
        if (command != 0x1f || offset is < -30 or > 0 || arg > 0xffff)
            return (0, null);
        var (rc, output, error) = SysfsHelper.RunProcessWithStderr(SysfsHelper.SudoPath,
            ["-n", SysfsHelper.GpuHelperPath, "z13-igpu-co", offset.ToString(System.Globalization.CultureInfo.InvariantCulture)], 10000);
        if (rc != 0)
        {
            Helpers.Logger.WriteLine($"iGPU CO helper failed: {error}");
            return (0, null);
        }
        var fields = output.Trim().Split(' ').Select(s => s.Split('=', 2))
            .Where(p => p.Length == 2).ToDictionary(p => p[0], p => p[1]);
        return uint.TryParse(fields.GetValueOrDefault("smu_status"), out uint status) &&
               uint.TryParse(fields.GetValueOrDefault("arg0"), out uint result)
            ? (status, [result]) : (0, null);
    }
}
