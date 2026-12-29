using System.Buffers.Binary;

namespace GHelper.Linux.Platform.Linux;

// The legacy Strix Halo compatibility table, version 0x64020c, 3664 bytes.
internal static class Z13PowerTable
{
    internal const uint Version = 0x64020c;
    internal const int Size = 3664;
    internal readonly record struct Header(float Spl, float Sppt, float Fppt, float? ApuSlow);

    internal static Header Decode(ReadOnlySpan<byte> table)
    {
        if (table.Length != Size) throw new IOException($"Invalid PM table size: {table.Length}");
        static float Read(ReadOnlySpan<byte> bytes, int offset) =>
            BitConverter.Int32BitsToSingle(BinaryPrimitives.ReadInt32LittleEndian(bytes.Slice(offset, 4)));
        float spl = Read(table, 0x000), fppt = Read(table, 0x008), sppt = Read(table, 0x010), apu = Read(table, 0x018);
        if (!float.IsFinite(spl) || !float.IsFinite(fppt) || !float.IsFinite(sppt) || spl <= 0 || fppt <= 0 || sppt <= 0)
            throw new IOException("Invalid PM power limits");
        return new(spl, sppt, fppt, float.IsFinite(apu) && apu > 0 ? apu : null);
    }
}
