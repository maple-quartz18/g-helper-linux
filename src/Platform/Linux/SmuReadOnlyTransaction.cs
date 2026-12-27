using System.Runtime.InteropServices;

namespace GHelper.Linux.Platform.Linux;

/// <summary>Read-only access to the zensmu DKMS atomic transaction ABI.</summary>
internal static class SmuReadOnlyTransaction
{
    // _IOWR(0xb7, 0, struct ryzen_smu_transaction); ABI is 9 u32s.
    internal const ulong TransactionIoctl = 0xC024B700;

    [StructLayout(LayoutKind.Sequential)]
    internal struct Transaction
    {
        public uint Kind, Selector, Status;
        public uint Arg0, Arg1, Arg2, Arg3, Arg4, Arg5;
    }

    [DllImport("libc", SetLastError = true)]
    private static extern int ioctl(int fd, ulong request, ref Transaction transaction);

    internal static int? DecodeMargin(uint status, uint arg0) =>
        status == 1 ? unchecked((short)(arg0 & 0xffff)) : null;

    internal static int? ReadIgpuMargin(string path)
    {
        try
        {
            using var handle = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            var tx = new Transaction { Kind = 0, Selector = 0x20 };
            if (ioctl(handle.DangerousGetHandle().ToInt32(), TransactionIoctl, ref tx) != 0)
            {
                Helpers.Logger.WriteLine($"iGPU CO ioctl failed: errno={Marshal.GetLastPInvokeError()}");
                return null;
            }
            if (tx.Status != 1)
                Helpers.Logger.WriteLine($"iGPU CO read rejected: SMU status=0x{tx.Status:X2}");
            return DecodeMargin(tx.Status, tx.Arg0);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Helpers.Logger.WriteLine("iGPU CO read unavailable", ex);
            return null;
        }
    }
}
