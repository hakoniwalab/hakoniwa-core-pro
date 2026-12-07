#pragma once

#include "hako_srv_msgs/pdu_ctype_ServiceRequestHeader.h"
#include "hako_srv_msgs/pdu_ctype_ServiceResponseHeader.h"
#include "pdu_primitive_ctypes.h"

#include <cstddef>
#include <cstring>

namespace hako::service {

/*
 * Bytes in use of a service packet of len bytes: its MetaData total_size when
 * the MetaData is valid and consistent, else len.
 *
 * Consistent: supported magic/version, and
 *   WIRE_SIZE <= base_off, base_off + header_size <= heap_off <= total_size <= len.
 *
 * A packet without consistent MetaData is copied whole, as before (#133).
 */
inline size_t packet_used_size(const char* packet, size_t len, size_t header_size)
{
    if (hako_pdu_classify_metadata(packet, len) != HAKO_PDU_METADATA_VALID) {
        return len;
    }
    HakoPduMetaDataType meta;
    static_assert(sizeof(meta) == HAKO_PDU_META_DATA_WIRE_SIZE, "PDU MetaData wire size");
    std::memcpy(&meta, packet, sizeof(meta));
    const size_t base_off = meta.base_off;
    const size_t heap_off = meta.heap_off;
    const size_t total = meta.total_size;
    if (base_off < HAKO_PDU_META_DATA_WIRE_SIZE || heap_off < base_off ||
        heap_off - base_off < header_size || total < heap_off || total > len) {
        return len;
    }
    return total;
}

inline size_t request_used_size(const char* packet, size_t len)
{
    return packet_used_size(packet, len, sizeof(Hako_ServiceRequestHeader));
}

inline size_t response_used_size(const char* packet, size_t len)
{
    return packet_used_size(packet, len, sizeof(Hako_ServiceResponseHeader));
}

} // namespace hako::service
