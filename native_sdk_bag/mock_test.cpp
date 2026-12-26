#include "collector.hpp"
#include <cassert>
#include <iostream>
#include <sstream>
#include <string>
using namespace onibi_sdk_bag;

namespace {
int preparations = 0, lists = 0, quantities = 0, forbidden = 0;
bool fail_prepare = false, change = false, oversize = false;
Result prep(void* token) {
    assert(token != nullptr);
    ++preparations;
    return fail_prepare ? Result::Unsupported : Result::Ok;
}
Result list(uint32_t id, HybridInventorySlot* rows, uint32_t capacity, uint32_t* count) {
    assert(id == 0 && rows && count && capacity == 400);
    ++lists;
    if (oversize) { *count = 401; return Result::Ok; }
    *count = 3;
    rows[0] = {2,10,3}; rows[1] = {19,10,5}; rows[2] = {399,20,1};
    if (change && lists % 2 == 0) rows[0].quantity = 4;
    return Result::Ok;
}
Result quantity(uint32_t id, uint32_t* total) {
    assert(id == 10 && total);
    ++quantities; *total = 8; return Result::Ok;
}
Result forbidden_enable(void*) { ++forbidden; return Result::Conflict; }
}

int main(int argc, char** argv) {
    HybridInventory service{};
    service.size = sizeof(service); service.version = 1;
    service.prepareReadOnly = prep; service.getSlots = list; service.getQuantity = quantity;
    service.enable = forbidden_enable;
    HybridServices services{};
    services.size = sizeof(services); services.version = 1; services.inventory = &service;
    HybridHost host{};
    host.size = sizeof(host); host.abi = HYBRID_ABI; host.services = &services; host.token = &host;
    // ABI mismatch and missing read-only support cannot fall back to enable.
    service.size = 80;
    assert(!collect(&host, {10}));
    service.size = sizeof(service);
    auto previous = service.prepareReadOnly; service.prepareReadOnly = nullptr;
    assert(!collect(&host, {10})); service.prepareReadOnly = previous;
    assert(!collect(&host, {10,10}));
    assert(!collect(&host, {0}));
    assert(preparations == 0 && lists == 0 && quantities == 0);
    fail_prepare = true;
    auto bad = collect(&host, {10});
    assert(bad && bad->prepare == Result::Unsupported && bad->samples.empty() && bad->checks.empty());
    assert(lists == 0 && quantities == 0);
    if (argc > 1 && std::string_view(argv[1]) == "unsupported") {
        assert(write_document(std::cout, *bad, "mock-sdk", "fixture", 0, std::string(64,'0')));
        return 0;
    }
    fail_prepare = false;
    oversize = true; assert(!collect(&host, {10})); oversize = false;
    assert(quantities == 0);
    lists = 0;
    if (argc > 1 && std::string_view(argv[1]) == "changed") change = true;
    const auto capture = collect(&host, {10});
    assert(capture && capture->samples.size() == 2 && capture->checks.size() == 1);
    assert(lists == 2 && quantities == 1 && forbidden == 0);
    std::ostringstream stream;
    assert(!write_document(stream, *capture, "bad/session", "fixture", 0, std::string(64,'0')));
    assert(stream.str().empty());
    assert(write_document(std::cout, *capture, "mock-sdk", "fixture", 0, std::string(64,'0')));
}
