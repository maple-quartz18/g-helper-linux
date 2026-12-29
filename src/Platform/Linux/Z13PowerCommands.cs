namespace GHelper.Linux.Platform.Linux;

internal static class Z13PowerCommands
{
    internal enum Operation { Profile, Fast, Slow, ApuSlow }
    internal readonly record struct Command(uint Opcode, int Watts);

    internal static Command[] Plan(Operation operation, int sustained, int fast, int slow, int? apuSlow) =>
        operation switch
        {
            Operation.Fast => [new(0x15, fast)],
            Operation.Slow => [new(0x16, fast)],
            Operation.ApuSlow => [new(0x23, fast)],
            Operation.Profile when apuSlow is int apu =>
                [new(0x14, sustained), new(0x15, fast), new(0x16, slow), new(0x23, apu)],
            Operation.Profile => [new(0x14, sustained), new(0x15, fast), new(0x16, slow)],
            _ => throw new ArgumentOutOfRangeException(nameof(operation))
        };
}
