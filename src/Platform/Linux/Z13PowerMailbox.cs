using System.Globalization;

namespace GHelper.Linux.Platform.Linux;

internal static class Z13PowerMailbox
{
    private static readonly Lazy<bool> Available = new(() =>
    {
        var (rc, output, _) = SysfsHelper.RunProcessWithStderr(SysfsHelper.SudoPath,
            ["-n", SysfsHelper.GpuHelperPath, "z13-power", "probe"], 3000);
        return rc == 0 && output.Trim() == "z13-power-v1";
    });

    internal static bool IsAvailable => Available.Value;

    internal static (uint Status, uint[]? Results) Send(uint command, uint milliwatts)
    {
        if (!Available.Value || command is not (0x14 or 0x15 or 0x16 or 0x23) ||
            milliwatts is < 1000 or > 120000)
            return (0, null);
        var (rc, output, error) = SysfsHelper.RunProcessWithStderr(SysfsHelper.SudoPath,
            ["-n", SysfsHelper.GpuHelperPath, "z13-power", $"0x{command:X}", milliwatts.ToString(CultureInfo.InvariantCulture)], 10000);
        if (rc != 0)
        {
            Helpers.Logger.WriteLine($"Z13 atomic MP1 request failed: {error}");
            return (0, null);
        }
        var fields = output.Trim().Split(' ').Select(s => s.Split('=', 2))
            .Where(p => p.Length == 2).ToDictionary(p => p[0], p => p[1]);
        return uint.TryParse(fields.GetValueOrDefault("smu_status"), out uint status) &&
            uint.TryParse(fields.GetValueOrDefault("arg0"), out uint arg)
            ? (status, [arg]) : (0, null);
    }
}
