#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

#include "hako_service_packet_size.hpp"

namespace {

using hako::service::packet_used_size;
using hako::service::request_used_size;
using hako::service::response_used_size;

constexpr size_t kHeader = 16;

std::vector<char> packet(size_t len, uint32_t base_off, uint32_t heap_off, uint32_t total,
                         uint32_t magic = HAKO_PDU_META_DATA_MAGICNO,
                         uint32_t version = HAKO_PDU_META_DATA_VERSION)
{
    std::vector<char> buffer(len, 0x5a);
    HakoPduMetaDataType meta{};
    meta.magicno = magic;
    meta.version = version;
    meta.base_off = base_off;
    meta.heap_off = heap_off;
    meta.total_size = total;
    std::memcpy(buffer.data(), &meta, sizeof(meta));
    return buffer;
}

TEST(HakoServicePacketSize, ConsistentMetaDataGivesTotalSize)
{
    auto p = packet(4096, 24, 64, 1000);
    EXPECT_EQ(packet_used_size(p.data(), p.size(), kHeader), 1000u);
}

TEST(HakoServicePacketSize, NoHeapGivesBaseEnd)
{
    auto p = packet(4096, 24, 64, 64);
    EXPECT_EQ(packet_used_size(p.data(), p.size(), kHeader), 64u);
}

TEST(HakoServicePacketSize, WholePacketInUse)
{
    auto p = packet(1000, 24, 64, 1000);
    EXPECT_EQ(packet_used_size(p.data(), p.size(), kHeader), 1000u);
}

TEST(HakoServicePacketSize, InconsistentMetaDataFallsBackToWholeLength)
{
    const size_t len = 4096;
    const std::vector<std::vector<char>> cases = {
        packet(len, 24, 64, 1000, 0x87654321U),                  // unknown magic
        packet(len, 24, 64, 1000, HAKO_PDU_META_DATA_MAGICNO, 2), // unknown version
        packet(len, 24, 200, 24),                                // total below heap_off
        packet(len, 8, 64, 1000),                                // base_off inside MetaData
        packet(len, 100, 64, 1000),                              // heap_off before base_off
        packet(len, 24, 32, 1000),                               // header does not fit in base
        packet(len, 24, 64, 5000),                               // total over the supplied length
    };
    for (const auto& p : cases) {
        EXPECT_EQ(packet_used_size(p.data(), p.size(), kHeader), len);
    }
}

TEST(HakoServicePacketSize, ShortOrMissingBufferFallsBackToLength)
{
    std::vector<char> zeros(4096, 0);  // no MetaData at all
    EXPECT_EQ(packet_used_size(zeros.data(), zeros.size(), kHeader), zeros.size());
    auto p = packet(4096, 24, 64, 1000);
    EXPECT_EQ(packet_used_size(p.data(), 16, kHeader), 16u);  // shorter than MetaData
    EXPECT_EQ(packet_used_size(nullptr, 100, kHeader), 100u);
}

TEST(HakoServicePacketSize, ServiceHeadersMustFitInBase)
{
    const uint32_t base = 24;
    auto req_fit = packet(8192, base, base + sizeof(Hako_ServiceRequestHeader), 4000);
    auto req_short = packet(8192, base, base + sizeof(Hako_ServiceRequestHeader) - 1, 4000);
    EXPECT_EQ(request_used_size(req_fit.data(), req_fit.size()), 4000u);
    EXPECT_EQ(request_used_size(req_short.data(), req_short.size()), req_short.size());
    auto res_fit = packet(8192, base, base + sizeof(Hako_ServiceResponseHeader), 4000);
    auto res_short = packet(8192, base, base + sizeof(Hako_ServiceResponseHeader) - 1, 4000);
    EXPECT_EQ(response_used_size(res_fit.data(), res_fit.size()), 4000u);
    EXPECT_EQ(response_used_size(res_short.data(), res_short.size()), res_short.size());
}

} // namespace
