namespace GHelper.Linux.Cli;

// Tests exercise the local hardware-control path without a running service.
internal static class ControlHost
{
    internal static bool Client => false;
    internal static string Require(params string[] args) =>
        throw new InvalidOperationException("Control service is unavailable in unit tests.");
}
