namespace GHelper.Linux.Platform.Linux;

public sealed partial class RyzenSmu
{
    internal sealed record DriverCapabilities(
        string? DriverVersion, uint? TableVersion, ulong? TableSize, bool SnapshotDevice)
    {
        internal bool LegacyHaloTable => TableVersion == 0x64020c && TableSize == 3664;
        internal bool ZensmuDkms => DriverVersion is "0.4.2" or "0.4.2-pm";

        // PM exposes a separate full snapshot device alongside the legacy table.
        internal bool FullPm => LegacyHaloTable && SnapshotDevice &&
            (DriverVersion == "0.4.2-pm" ||
             DriverVersion?.Contains("gfxco4-trace-retry500-rt2", StringComparison.Ordinal) == true);

        internal static DriverCapabilities Probe()
        {
            string? Text(string name)
            {
                try { return File.ReadAllText(SysfsHelper.HostPath(DriverPath + "/" + name)).Trim(); }
                catch (IOException) { return null; }
                catch (UnauthorizedAccessException) { return null; }
            }

            byte[]? Binary(string name, int size)
            {
                try { return ReadSysfsBytes(SysfsHelper.HostPath(DriverPath + "/" + name), size); }
                catch (IOException) { return null; }
                catch (UnauthorizedAccessException) { return null; }
            }

            var version = Binary("pm_table_version", 4);
            var size = Binary("pm_table_size", 8);
            string? driverVersion = Text("drv_version");
            if (driverVersion == null)
            {
                try { driverVersion = File.ReadAllText(SysfsHelper.HostPath("/sys/module/ryzen_smu/version")).Trim(); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            return new(driverVersion,
                version?.Length == 4 ? BitConverter.ToUInt32(version) : null,
                size?.Length == 8 ? BitConverter.ToUInt64(size) : null,
                File.Exists(SysfsHelper.HostPath("/dev/ryzen_smu_pm_snapshot")));
        }
    }

    internal DriverCapabilities? Capabilities { get; private set; }
}
