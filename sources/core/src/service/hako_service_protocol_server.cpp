#include "hako_service_protocol_server.hpp"
#include "hako_pro.hpp"
#include "hako_service_packet_size.hpp"

#include <cstring>

namespace {

bool completes_request(int status, int result_code)
{
    return status == hako::service::HAKO_SERVICE_STATUS_DONE
        || result_code == hako::service::HAKO_SERVICE_RESULT_CODE_INVALID;
}

} // namespace

bool hako::service::HakoServiceServerProtocol::initialize(const char* serviceName, const char* assetName)
{
    if (server_ == nullptr) {
        return false;
    }
    bool ret = server_->initialize(serviceName, assetName);
    if (!ret) {
        std::cerr << "ERROR: server_->initialize() failed" << std::endl;
        return false;
    }
    if (server_->get_request_pdu_size() <= 0 || server_->get_response_pdu_size() <= 0) {
        std::cerr << "ERROR: request_pdu_size_ or response_pdu_size_ is invalid" << std::endl;
        return false;
    }
    if (auto pro_data = hako::data::pro::hako_pro_get_data()) {
        run_generation_ = pro_data->get_run_generation();
    }
    request_user_buffer_ = std::make_unique<char[]>(server_->get_request_pdu_size());
    response_user_buffer_ = std::make_unique<char[]>(server_->get_response_pdu_size());
    if (request_user_buffer_ == nullptr || response_user_buffer_ == nullptr) {
        std::cerr << "ERROR: request_user_buffer_ or response_user_buffer_ is null" << std::endl;
        return false;
    }
    return true;
}
/*
 * result:
 *  data_recv_in: true if data is received
 *  return value: true if received packet is valid or no data received
 */
bool hako::service::HakoServiceServerProtocol::recv_request(int client_id, HakoCpp_ServiceRequestHeader& header, bool& data_recv_in)
{
    data_recv_in = false;
    if (server_->recv_request(client_id) != nullptr) {
        // data received
        data_recv_in = true;
        if (!convertor_request_.pdu2cpp((char*)server_->get_temp_request_buffer(), header)) {
            std::cerr << "ERROR: convertor.pdu2cpp() failed" << std::endl;
            return false;
        }
        if (!validate_header(header)) {
            std::cerr << "ERROR: header is invalid" << std::endl;
            return false;
        }
        return true;
    }
    // no data received
    return true;
}

bool hako::service::HakoServiceServerProtocol::validate_header(HakoCpp_ServiceRequestHeader& header)
{
    if (header.service_name != server_->get_service_name()) {
        std::cerr << "ERROR: service_name is invalid: " << header.service_name << std::endl;
        return false;
    }
    if (server_->is_exist_client(header.client_name) == false) {
        std::cerr << "ERROR: client_name is invalid: " << header.client_name << std::endl;
        return false;
    }
    if (header.opcode >= HAKO_SERVICE_OPERATION_NUM) {
        std::cerr << "ERROR: opcode is invalid: " << header.opcode << std::endl;
        return false;
    }
    return true;
}
bool hako::service::HakoServiceServerProtocol::copy_user_buffer(const HakoCpp_ServiceRequestHeader& header)
{
    char* src = (char*)server_->get_temp_request_buffer();
    char* dst = (char*)request_user_buffer_.get();
    // The temp buffer holds only the bytes in use (#133): copy those.
    const size_t src_len = hako::service::request_used_size(src, server_->get_request_pdu_size());
    memcpy(dst, src, src_len);
    request_header_ = header;
    request_generation_ = run_generation_;
    return true;
}
/*
 * The server object outlives a run (server_create returns the existing one), so a
 * request left DOING when the simulation stopped would block the next run (#109).
 */
void hako::service::HakoServiceServerProtocol::reset_if_new_run()
{
    auto pro_data = hako::data::pro::hako_pro_get_data();
    if (!pro_data) {
        return;
    }
    const uint32_t generation = pro_data->get_run_generation();
    if (generation == run_generation_) {
        return;
    }
    server_->reset_run_state();
    request_header_ = HakoCpp_ServiceRequestHeader{};
    percentage_ = 0;
    last_progress_time_ = 0;
    run_generation_ = generation;
}
hako::service::HakoServiceServerEventType hako::service::HakoServiceServerProtocol::poll()
{
    reset_if_new_run();
    HakoCpp_ServiceRequestHeader header;
    auto event = HAKO_SERVICE_SERVER_EVENT_NONE;
    auto client_id = server_->get_current_client_id();
    HakoServiceServerStateType state = server_->get_state();
    auto pro_data = hako::data::pro::hako_pro_get_data();
    if (!pro_data) {
        std::cerr << "ERROR: hako_asset_impl_register_data_recv_event(): pro_data is null" << std::endl;
        return HAKO_SERVICE_SERVER_EVENT_NONE;
    }

    bool data_recv_in = false;
    bool result = recv_request(client_id, header, data_recv_in);
    if (result == false) {
        std::cerr << "ERROR: recv_request() failed" << std::endl;
        if (!send_response(HAKO_SERVICE_STATUS_ERROR, HAKO_SERVICE_RESULT_CODE_INVALID, request_header_)) {
            std::cerr << "ERROR: send_response() failed" << std::endl;
        }
        return HAKO_SERVICE_SERVER_EVENT_NONE;
    }
    else if (data_recv_in == false) {
        if ((state == HAKO_SERVICE_SERVER_STATE_DOING) && (request_header_.status_poll_interval_msec > 0)) {
            const auto now = pro_data->get_world_time_usec();
            const auto interval_usec =
                static_cast<HakoTimeType>(request_header_.status_poll_interval_msec) * 1000;
            if (now - last_progress_time_ >= interval_usec) {
                if (send_response(HAKO_SERVICE_STATUS_DOING, HAKO_SERVICE_RESULT_CODE_OK, request_header_)) {
                    last_progress_time_ = now;
                } else {
                    std::cerr << "ERROR: send_response() failed" << std::endl;
                }
            }
        }
        return HAKO_SERVICE_SERVER_EVENT_NONE;
    }
    // data received
    switch (state) {
        case HAKO_SERVICE_SERVER_STATE_IDLE:
            if (header.opcode == HAKO_SERVICE_OPERATION_CODE_REQUEST) {
                event = HAKO_SERVICE_SERVER_REQUEST_IN;
                copy_user_buffer(header);
                server_->event_start_service(client_id);
                percentage_ = 0;
                last_progress_time_ = pro_data->get_world_time_usec();
            }
            else if (header.opcode == HAKO_SERVICE_OPERATION_CODE_CANCEL) {
                event = HAKO_SERVICE_SERVER_EVENT_NONE;
                std::cout << "WARNING: cancel request is received but service is not started" << std::endl;
            }
            else {
                if (!send_response(HAKO_SERVICE_STATUS_ERROR, HAKO_SERVICE_RESULT_CODE_INVALID, header)) {
                    std::cerr << "ERROR: send_response() failed" << std::endl;
                }
            }
            break;
        case HAKO_SERVICE_SERVER_STATE_DOING:
            if (header.opcode == HAKO_SERVICE_OPERATION_CODE_CANCEL) {
                event = HAKO_SERVICE_SERVER_REQUEST_CANCEL;
                server_->event_cancel_service(client_id);
            }
            else {
                if (!send_response(HAKO_SERVICE_STATUS_DOING, HAKO_SERVICE_RESULT_CODE_BUSY, header)) {
                    std::cerr << "ERROR: send_response() failed" << std::endl;
                }
            }
            break;
        case HAKO_SERVICE_SERVER_STATE_CANCELING:
            if (!send_response(HAKO_SERVICE_STATUS_CANCELING, HAKO_SERVICE_RESULT_CODE_BUSY, header)) {
                std::cerr << "ERROR: send_response() failed" << std::endl;
            }
            break;
        default:
            std::cerr << "ERROR: Unknown service server state: " << state << std::endl;
            break;
    }
    return event;
}

void* hako::service::HakoServiceServerProtocol::get_request()
{
    if (server_->get_state() != HAKO_SERVICE_SERVER_STATE_DOING) {
        return nullptr;
    }
    return request_user_buffer_.get();
}
void hako::service::HakoServiceServerProtocol::set_response_header(
    HakoCpp_ServiceResponseHeader& header, HakoServiceStatusType status,
    HakoServiceResultCodeType result_code, const HakoCpp_ServiceRequestHeader& request)
{
    header.request_id = request.request_id;
    header.service_name = server_->get_service_name();
    header.client_name = server_->get_client_name(server_->get_current_client_id());
    header.status = status;
    header.processing_percentage = result_code == HAKO_SERVICE_RESULT_CODE_BUSY
        ? 0 : static_cast<Hako_uint8>(percentage_);
    header.result_code = result_code;
    //debug
    //std::cout << "INFO: set_response_header() request_id=" << header.request_id << std::endl;
    //std::cout << "INFO: set_response_header() service_name=" << header.service_name << std::endl;
    //std::cout << "INFO: set_response_header() client_name=" << header.client_name << std::endl;
    //std::cout << "INFO: set_response_header() status=" << (int)header.status << std::endl;
    //std::cout << "INFO: set_response_header() processing_percentage=" << (int)header.processing_percentage << std::endl;
    //std::cout << "INFO: set_response_header() result_code=" << (int)header.result_code << std::endl;
}
bool hako::service::HakoServiceServerProtocol::send_packet(char* packet, int packet_len, bool complete)
{
    const auto client_id = server_->get_current_client_id();
    if (!server_->send_response(client_id, packet, packet_len)) {
        return false;
    }
    if (complete) {
        server_->event_done_service(client_id);
        server_->next_client();
    }
    return true;
}
bool hako::service::HakoServiceServerProtocol::reply_to_current_request(char* packet, int packet_len)
{
    auto pro_data = hako::data::pro::hako_pro_get_data();
    const uint32_t generation = pro_data ? pro_data->get_run_generation() : run_generation_;
    const auto state = server_->get_state();
    if (generation != request_generation_ ||
        (state != HAKO_SERVICE_SERVER_STATE_DOING && state != HAKO_SERVICE_SERVER_STATE_CANCELING)) {
        std::cerr << "WARN: response dropped: its request belongs to run " << request_generation_
                  << ", current run " << generation << ", server state " << state << std::endl;
        return false;
    }
    HakoPduMetaDataType metadata;
    Hako_ServiceResponseHeader header;
    if (packet == nullptr || packet_len < static_cast<int>(sizeof(metadata) + sizeof(header))) {
        return false;
    }
    std::memcpy(&metadata, packet, sizeof(metadata));
    if (HAKO_PDU_METADATA_IS_INVALID(&metadata) || metadata.base_off < HAKO_PDU_META_DATA_SIZE()
        || metadata.base_off > static_cast<std::size_t>(packet_len) - sizeof(header)) {
        return false;
    }
    std::memcpy(&header, packet + metadata.base_off, sizeof(header));
    return send_packet(packet, packet_len, completes_request(header.status, header.result_code));
}
void hako::service::HakoServiceServerProtocol::cancel_done()
{
    if (!send_response(HAKO_SERVICE_STATUS_DONE, HAKO_SERVICE_RESULT_CODE_CANCELED, request_header_)) {
        std::cerr << "ERROR: send_response() failed" << std::endl;
    }
}

void* hako::service::HakoServiceServerProtocol::get_response_buffer(HakoServiceStatusType status, HakoServiceResultCodeType result_code)
{
    HakoCpp_ServiceResponseHeader header;
    //std::cout << "INFO: get_response_buffer() called" << std::endl;
    //std::cout << "INFO: get_response_buffer() status=" << (int)status << std::endl;
    //std::cout << "INFO: get_response_buffer() result_code=" << (int)result_code << std::endl;
    set_response_header(header, status, result_code, request_header_);
    int pdu_size = convertor_response_.cpp2pdu(header, (char*)response_user_buffer_.get(), server_->get_response_pdu_size());
    if (pdu_size < 0) {
        std::cerr << "ERROR: convertor.cpp2pdu() failed" << std::endl;
        return nullptr;
    }
    return response_user_buffer_.get();
}
bool hako::service::HakoServiceServerProtocol::send_response(
    HakoServiceStatusType status, HakoServiceResultCodeType result_code,
    const HakoCpp_ServiceRequestHeader& request)
{
    HakoCpp_ServiceResponseHeader header;
    set_response_header(header, status, result_code, request);
    auto* packet = static_cast<char*>(server_->get_temp_response_buffer());
    const auto packet_len = server_->get_response_pdu_size();
    int pdu_size = convertor_response_.cpp2pdu(header, packet, packet_len);
    if (pdu_size < 0) {
        std::cerr << "ERROR: convertor.cpp2pdu() failed" << std::endl;
        return false;
    }
    return send_packet(packet, packet_len, completes_request(status, result_code));
}
