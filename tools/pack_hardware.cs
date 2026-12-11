using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;

// Windows topology and memory probes that also work without WMI.
public static class PackHardware
{
    private const int RelationProcessorCore = 0;
    private const int RelationCache = 2;
    private const int RelationProcessorPackage = 3;
    private const int RelationAll = 0xffff;
    private const int ErrorInsufficientBuffer = 122;
    private const int HeaderSize = 8;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetLogicalProcessorInformationEx(int relationship, IntPtr buffer, ref int bytes);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GlobalMemoryStatusEx(ref MemoryStatus status);

    [DllImport("kernel32.dll")]
    private static extern bool GetPhysicallyInstalledSystemMemory(out ulong kilobytes);

    [DllImport("kernel32.dll")]
    public static extern bool IsProcessorFeaturePresent(uint feature);

    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatus
    {
        public uint Length, Load;
        public ulong Physical, AvailablePhysical, PageFile, AvailablePageFile;
        public ulong Virtual, AvailableVirtual, AvailableExtendedVirtual;
    }

    public sealed class Memory
    {
        public ulong TotalVisibleBytes { get; set; }
        public ulong AvailableBytesAtCollection { get; set; }
        public ulong? InstalledBytes { get; set; }
    }

    public sealed class Topology
    {
        public int Packages { get; set; }
        public int Cores { get; set; }
        public int LogicalProcessors { get; set; }
        public List<Core> CoreTypes { get; private set; }
        public List<Cache> Caches { get; private set; }

        public Topology()
        {
            CoreTypes = new List<Core>();
            Caches = new List<Cache>();
        }
    }

    public sealed class Core
    {
        public int EfficiencyClass { get; set; }
        public int Threads { get; set; }
    }

    public sealed class Cache
    {
        public int Level { get; set; }
        public string Kind { get; set; }
        public int Bytes { get; set; }
        public int LineBytes { get; set; }
        public int Associativity { get; set; }
        public int SharingLogicalProcessors { get; set; }
    }

    public static Memory ReadMemory()
    {
        var status = new MemoryStatus { Length = (uint)Marshal.SizeOf(typeof(MemoryStatus)) };
        if (!GlobalMemoryStatusEx(ref status))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        ulong installed;
        return new Memory
        {
            TotalVisibleBytes = status.Physical,
            AvailableBytesAtCollection = status.AvailablePhysical,
            InstalledBytes = GetPhysicallyInstalledSystemMemory(out installed)
                ? (ulong?)(installed * 1024) : null
        };
    }

    private static int CountThreads(IntPtr data, int dataBytes, int countOffset, int masksOffset)
    {
        // GROUP_AFFINITY contains a KAFFINITY mask followed by four WORD fields.
        int affinitySize = IntPtr.Size + 8;
        int groupCount = (ushort)Marshal.ReadInt16(data, countOffset);
        // Older Windows headers reserved these bytes in CACHE_RELATIONSHIP.
        if (groupCount == 0)
            groupCount = 1;
        if (groupCount > (dataBytes - masksOffset) / affinitySize)
            throw new InvalidOperationException("Incomplete Windows processor affinity record");

        int threads = 0;
        for (int group = 0; group < groupCount; ++group)
        {
            int offset = masksOffset + group * affinitySize;
            ulong mask = IntPtr.Size == 8 ? (ulong)Marshal.ReadInt64(data, offset)
                                        : (uint)Marshal.ReadInt32(data, offset);
            while (mask != 0)
            {
                mask &= mask - 1;
                ++threads;
            }
        }
        return threads;
    }

    public static Topology ReadTopology()
    {
        int bytes = 0;
        if (!GetLogicalProcessorInformationEx(RelationAll, IntPtr.Zero, ref bytes)
            && Marshal.GetLastWin32Error() != ErrorInsufficientBuffer)
            throw new Win32Exception(Marshal.GetLastWin32Error());

        IntPtr buffer = Marshal.AllocHGlobal(bytes);
        try
        {
            if (!GetLogicalProcessorInformationEx(RelationAll, buffer, ref bytes))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            var topology = new Topology();
            string[] cacheKinds = { "Unified", "Instruction", "Data", "Trace" };
            for (int offset = 0; offset < bytes;)
            {
                IntPtr record = IntPtr.Add(buffer, offset);
                if (bytes - offset < HeaderSize)
                    throw new InvalidOperationException("Incomplete Windows processor topology header");
                int recordBytes = Marshal.ReadInt32(record, 4);
                int relationship = Marshal.ReadInt32(record);
                if (recordBytes < HeaderSize || recordBytes > bytes - offset)
                    throw new InvalidOperationException("Invalid Windows processor topology record length");
                IntPtr data = IntPtr.Add(record, HeaderSize);
                int dataBytes = recordBytes - HeaderSize;
                if (relationship == RelationProcessorPackage)
                    ++topology.Packages;
                if (relationship == RelationProcessorCore && dataBytes >= 24)
                {
                    // PROCESSOR_RELATIONSHIP has a 24-byte descriptor before the masks.
                    int threads = CountThreads(data, dataBytes, 22, 24);
                    topology.CoreTypes.Add(new Core
                    {
                        EfficiencyClass = Marshal.ReadByte(data, 1),
                        Threads = threads
                    });
                    ++topology.Cores;
                    topology.LogicalProcessors += threads;
                }
                if (relationship == RelationCache && dataBytes >= 32)
                {
                    // CACHE_RELATIONSHIP starts with a 32-byte cache descriptor.
                    int kind = Marshal.ReadInt32(data, 8);
                    topology.Caches.Add(new Cache
                    {
                        Level = Marshal.ReadByte(data),
                        Associativity = Marshal.ReadByte(data, 1),
                        LineBytes = (ushort)Marshal.ReadInt16(data, 2),
                        Bytes = Marshal.ReadInt32(data, 4),
                        Kind = kind >= 0 && kind < cacheKinds.Length ? cacheKinds[kind] : kind.ToString(),
                        SharingLogicalProcessors = CountThreads(data, dataBytes, 30, 32)
                    });
                }
                offset += recordBytes;
            }
            return topology;
        }
        finally
        {
            Marshal.FreeHGlobal(buffer);
        }
    }
}
