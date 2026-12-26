#pragma once
// Original read-only client core for the externally supplied public
// Musubi 1.16.1 SDK. This file does not create/register/load a plugin.
#include <Hybrid.h>
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <locale>
#include <sstream>
#include <ostream>
#include <string_view>
#include <vector>

namespace onibi_sdk_bag {
using Result = HybridInventoryResult;
constexpr uint32_t slot_limit = 400;
constexpr uint32_t id_limit = 65534;
constexpr uint32_t quantity_limit = 65535;

struct Sample {
    Result result = Result::Invalid;
    uint32_t count = 0;
    std::array<HybridInventorySlot, slot_limit> rows{};
};
struct QuantityCheck {
    uint32_t id;
    Result result;
    std::optional<uint32_t> total;
};
struct Capture {
    Result prepare;
    std::vector<Sample> samples;
    std::vector<QuantityCheck> checks;
};

inline const char* result_name(Result result) {
    switch (result) {
    case Result::Ok: return "Ok";
    case Result::NotReady: return "NotReady";
    case Result::Invalid: return "Invalid";
    case Result::TooSmall: return "TooSmall";
    case Result::Updating: return "Updating";
    case Result::Unsupported: return "Unsupported";
    case Result::Conflict: return "Conflict";
    }
    return nullptr;
}

inline bool valid_id(uint32_t value) { return value > 0 && value <= id_limit; }

inline bool valid_sample(const Sample& sample) {
    if (!result_name(sample.result) || sample.count > slot_limit) return false;
    if (sample.result != Result::Ok) return sample.result == Result::TooSmall || sample.count == 0;
    std::array<bool, slot_limit> seen{};
    for (uint32_t i = 0; i < sample.count; ++i) {
        const auto& row = sample.rows[i];
        if (row.index >= slot_limit || seen[row.index] || !valid_id(row.itemId)
            || row.quantity == 0 || row.quantity > quantity_limit) return false;
        seen[row.index] = true;
    }
    return true;
}

// The caller must independently verify game/API compatibility and supply
// a valid host/token. No host lookup, game handles, hooks or background jobs.
// Nullopt means incompatible ABI or malformed result, never an empty bag.
inline std::optional<Capture> collect(const HybridHost* host, const std::vector<uint32_t>& check_ids) {
    if (!host || host->size < offsetof(HybridHost, services) + sizeof(host->services)
        || host->abi != HYBRID_ABI || !host->token || !host->services
        || host->services->size < offsetof(HybridServices, inventory) + sizeof(host->services->inventory)
        || host->services->version != 1 || !host->services->inventory
        || check_ids.size() > slot_limit) return std::nullopt;
    const auto* service = host->services->inventory;
    if (service->size != sizeof(HybridInventory) || service->version != 1
        || !service->prepareReadOnly || !service->getSlots
        || (!check_ids.empty() && !service->getQuantity)) return std::nullopt;
    for (size_t i = 0; i < check_ids.size(); ++i) {
        if (!valid_id(check_ids[i])) return std::nullopt;
        for (size_t j = 0; j < i; ++j) if (check_ids[i] == check_ids[j]) return std::nullopt;
    }
    Capture capture{};
    capture.prepare = service->prepareReadOnly(host->token);
    if (!result_name(capture.prepare)) return std::nullopt;
    if (capture.prepare != Result::Ok) return capture;
    // The pinned implementation's fixed bound fits one caller-owned buffer.
    // Avoid a count-only query being mistaken for a full enumeration.
    for (int i = 0; i < 2; ++i) {
        Sample sample{};
        sample.result = service->getSlots(0, sample.rows.data(), slot_limit, &sample.count);
        if (!valid_sample(sample)) return std::nullopt;
        capture.samples.push_back(sample);
    }
    for (uint32_t id : check_ids) {
        uint32_t total = 0;
        auto status = service->getQuantity(id, &total);
        if (!result_name(status) || (status == Result::Ok && total > slot_limit * quantity_limit))
            return std::nullopt;
        capture.checks.push_back({id, status, status == Result::Ok
            ? std::optional<uint32_t>(total) : std::nullopt});
    }
    return capture;
}

inline bool valid_local_id(std::string_view value) {
    if (value.empty() || value.size() > 128) return false;
    for (char c : value) {
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
              || (c >= '0' && c <= '9') || c == '_' || c == '-')) return false;
    }
    return true;
}

inline bool valid_digest(std::string_view value) {
    if (value.size() != 64) return false;
    for (char c : value) if (!((c >= 'a' && c <= 'f') || (c >= '0' && c <= '9'))) return false;
    return true;
}

// Stream only normalized API results, no memory, addresses, paths, or game text.
// Caller-supplied identity/fingerprint are declarations, not runtime attestation.
inline bool write_document(std::ostream& destination, const Capture& c,
                           std::string_view session, std::string_view character,
                           uint64_t revision, std::string_view build_sha256) {
    if (!valid_local_id(session) || !valid_local_id(character) || !valid_digest(build_sha256)
        || !result_name(c.prepare) || c.samples.size() != (c.prepare == Result::Ok ? 2u : 0u)
        || c.checks.size() > slot_limit || (c.prepare != Result::Ok && !c.checks.empty()))
        return false;
    for (const auto& sample : c.samples) if (!valid_sample(sample)) return false;
    for (size_t i = 0; i < c.checks.size(); ++i) {
        const auto& check = c.checks[i];
        if (!valid_id(check.id) || !result_name(check.result)
            || (check.result == Result::Ok) != check.total.has_value()
            || (check.total && *check.total > slot_limit * quantity_limit)) return false;
        for (size_t j = 0; j < i; ++j) if (check.id == c.checks[j].id) return false;
    }
    std::ostringstream out;
    out.imbue(std::locale::classic());
    out << "{\"sdk_bag_schema\":1,\"source\":\"declared-musubi-sdk-results\","
        << "\"sdk_commit\":\"97c30e94dec91b0fc84595907f5e278cf882fe0d\","
        << "\"sdk_api\":\"1.16.1\",\"sdk_abi\":1,\"inventory_service_version\":1,"
        << "\"inventory_service_size\":96,\"game_product_version\":\"1.28.8.0\","
        << "\"session\":\"" << session << "\",\"character\":\"" << character
        << "\",\"revision\":" << revision << ",\"build_sha256\":\"" << build_sha256
        << "\",\"prepare_result\":\"" << result_name(c.prepare)
        << "\",\"query_id\":0,\"samples\":[";
    bool first = true;
    for (const auto& sample : c.samples) {
        if (!first) out << ',';
        first = false;
        out << "{\"result\":\"" << result_name(sample.result)
            << "\",\"reported_count\":" << sample.count << ",\"slots\":[";
        if (sample.result == Result::Ok) for (uint32_t i = 0; i < sample.count; ++i) {
            if (i) out << ',';
            const auto& row = sample.rows[i];
            out << "{\"index\":" << row.index << ",\"itemId\":" << row.itemId
                << ",\"quantity\":" << row.quantity << '}';
        }
        out << "]}";
    }
    out << "],\"quantity_checks\":[";
    first = true;
    for (const auto& check : c.checks) {
        if (!first) out << ',';
        first = false;
        out << "{\"itemId\":" << check.id << ",\"result\":\""
            << result_name(check.result) << "\",\"total\":";
        if (check.total) out << *check.total; else out << "null";
        out << '}';
    }
    out << "]}\n";
    if (!out) return false;
    destination << out.str();
    return bool(destination);
}
}
