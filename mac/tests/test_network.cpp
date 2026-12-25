// SPDX-License-Identifier: GPL-2.0-or-later
// The co-op network code on macOS, on loopback only: the game's peer-to-peer sockets say through
// an epoll that a packet waits (a socket pair under kqueue), short waits do wait, and a large
// datagram leaves (macOS refuses more than 9216 bytes unless asked). The server link itself runs
// against a small stand-in for the server, made of the same shared headers.
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <optional>
#include <thread>
#include <vector>

#include "core/libraries/network/net.h"
#include "core/libraries/network/net_link.h"
#include "core/libraries/network/server_link.h"
#include "core/libraries/network/sockets.h"
#include "core/libraries/np/np_matching2/np_matching2_internal.h"
#include "core/libraries/np/np_matching2/np_matching2_signaling.h"
#include "core/file_sys/fs.h"
#include "common/singleton.h"
#include "shadnet.pb.h"

using namespace Libraries::Net;
using Clock = std::chrono::steady_clock;

static int failures;
#define CHECK(condition)                                                                           \
    do {                                                                                           \
        if (!(condition)) {                                                                        \
            std::printf("%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #condition);              \
            ++failures;                                                                            \
        }                                                                                          \
    } while (false)

namespace {

void TestReadiness() {
    const OrbisNetId id = sceNetSocket("p2p", ORBIS_NET_AF_INET, ORBIS_NET_SOCK_DGRAM_P2P, 0);
    CHECK(id >= 0);
    const OrbisNetId epoll = sceNetEpollCreate("wait", 0);
    CHECK(epoll >= 0);
    OrbisNetEpollEvent wanted{};
    wanted.events = ORBIS_NET_EPOLLIN;
    wanted.data.data_u32 = 77;
    CHECK(sceNetEpollControl(epoll, ORBIS_NET_EPOLL_CTL_ADD, id, &wanted) == 0);
    auto* file = Common::Singleton<Core::FileSys::HandleTable>::Instance()->GetFile(id);
    auto* socket = dynamic_cast<P2PSocket*>(file->socket.get());
    CHECK(socket != nullptr);
    if (socket == nullptr) {
        return;
    }

    OrbisNetEpollEvent events[4]{};
    // Nothing there: the waits last, one of half a millisecond too.
    auto start = Clock::now();
    CHECK(sceNetEpollWait(epoll, events, 4, 30'000) == 0);
    CHECK(Clock::now() - start >= std::chrono::milliseconds(28));
    start = Clock::now();
    for (int i = 0; i < 20; ++i) {
        CHECK(sceNetEpollWait(epoll, events, 4, 500) == 0);
    }
    CHECK(Clock::now() - start >= std::chrono::milliseconds(10));

    // Two packets: ready until both are read, and again for the next one; a wait ends at once.
    for (int round = 0; round < 3; ++round) {
        std::thread sender([&] {
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
            for (u8 n = 1; n <= 2; ++n) {
                socket->EnqueuePacket({htonl(INADDR_LOOPBACK), htons(9), htons(1), {n, n, n}});
            }
        });
        start = Clock::now();
        CHECK(sceNetEpollWait(epoll, events, 4, 2'000'000) == 1);
        CHECK(Clock::now() - start < std::chrono::milliseconds(500));
        CHECK((events[0].events & ORBIS_NET_EPOLLIN) != 0 && events[0].data.data_u32 == 77);
        sender.join();
        u8 bytes[16]{};
        CHECK(sceNetRecvfrom(id, bytes, sizeof(bytes), 0, nullptr, nullptr) == 3 && bytes[0] == 1);
        CHECK(sceNetEpollWait(epoll, events, 4, 0) == 1);
        CHECK(sceNetRecvfrom(id, bytes, sizeof(bytes), 0, nullptr, nullptr) == 3 && bytes[0] == 2);
        CHECK(sceNetEpollWait(epoll, events, 4, 0) == 0);
    }
    CHECK(sceNetEpollDestroy(epoll) == 0);
    CHECK(sceNetSocketClose(id) == 0);
}

// The co-op server's end of the link, as far as a game needs it: gives the cookie, takes the
// sealed hello, and sends every game frame back as if the peer it was for had answered.
class LoopbackServer {
public:
    LoopbackServer() {
        socket = ::socket(AF_INET, SOCK_DGRAM, 0);
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        CHECK(::bind(socket, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0);
        socklen_t length = sizeof(address);
        ::getsockname(socket, reinterpret_cast<sockaddr*>(&address), &length);
        port_nbo = address.sin_port;
        const int buffer = 1 << 20;
        ::setsockopt(socket, SOL_SOCKET, SO_SNDBUF, &buffer, sizeof(buffer));
        const timeval timeout{.tv_sec = 0, .tv_usec = 20'000};
        ::setsockopt(socket, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
        LinkAuth::Key secret;
        secret.fill(0x44);
        key = LinkAuth::ServerKeyOf(secret);
        thread = std::thread([this] { Main(); });
    }
    ~LoopbackServer() {
        stop = true;
        thread.join();
        ::close(socket);
    }

    u16 port_nbo = 0;
    std::atomic<int> hellos = 0;
    std::atomic<int> frames = 0;
    std::atomic<size_t> largest = 0;

private:
    void Main() {
        std::vector<u8> buffer(65536);
        std::optional<LinkAuth::Session> session;
        while (!stop) {
            sockaddr_in from{};
            socklen_t length = sizeof(from);
            const auto got = ::recvfrom(socket, buffer.data(), buffer.size(), 0,
                                        reinterpret_cast<sockaddr*>(&from), &length);
            if (got <= 0) {
                continue;
            }
            const auto send = [&](const std::vector<u8>& bytes) {
                CHECK(::sendto(socket, bytes.data(), bytes.size(), 0,
                               reinterpret_cast<sockaddr*>(&from),
                               length) == static_cast<ssize_t>(bytes.size()));
            };
            std::vector<u8> datagram(buffer.begin(), buffer.begin() + got);
            if (Link::KindOf(datagram) == Link::Kind::Hello) {
                std::vector<u8> plain;
                const auto hello = LinkAuth::Responder::Open(key, datagram, plain);
                if (!hello) {
                    LinkAuth::Cookie cookie;
                    cookie.fill(0x11);
                    send(Link::EncodeCookie(cookie, 0, key.pub));
                    continue;
                }
                CHECK(Link::DecodeHello(plain)->online_id == "mac-test");
                LinkAuth::Key ephemeral;
                ephemeral.fill(0x60);
                ephemeral[1] = static_cast<u8>(++hellos);
                auto answer = hello->Answer(Link::Encode(Link::Welcome{.accepted = true}), ephemeral);
                session.emplace(answer.session);
                send(answer.datagram);
                continue;
            }
            if (!session || session->Open(datagram) != LinkAuth::Session::Verdict::Ok) {
                continue;
            }
            datagram.resize(datagram.size() - LinkAuth::TrailerBytes);
            const auto data = Link::DecodeData(datagram);
            if (!data || data->frame.size() < 4) {
                continue;
            }
            ++frames;
            largest = std::max(largest.load(), data->frame.size() - 4);
            std::vector<u8> frame(data->frame.begin(), data->frame.end());
            std::swap(frame[0], frame[2]); // the peer's port and ours
            std::swap(frame[1], frame[3]);
            auto back = Link::EncodeData(data->addr_nbo, data->port_nbo, frame);
            const auto trailer = session->Seal(back);
            back.insert(back.end(), trailer.begin(), trailer.end());
            send(back);
        }
    }

    int socket = -1;
    LinkAuth::ServerKey key;
    std::atomic<bool> stop = false;
    std::thread thread;
};

// The whole way of a game's packet: its socket, the sealed link, the server, and back into the
// socket, where an epoll wait sees it.
void TestServerLink() {
    LoopbackServer server;
    ConfigureServerLink(htonl(INADDR_LOOPBACK), server.port_nbo, "mac-test", "a test's secret");
    SetServerLinkBuild("test build");
    CHECK(EnsureP2PTransport());
    for (int i = 0; i < 300 && !ServerLinkWelcomed(); ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    CHECK(ServerLinkWelcomed());

    const OrbisNetId id = sceNetSocket("game", ORBIS_NET_AF_INET, ORBIS_NET_SOCK_DGRAM_P2P, 0);
    OrbisNetSockaddrIn local{};
    local.sin_len = sizeof(local);
    local.sin_family = ORBIS_NET_AF_INET;
    local.sin_port = htons(3658);
    local.sin_vport = htons(30000);
    CHECK(sceNetBind(id, reinterpret_cast<OrbisNetSockaddr*>(&local), sizeof(local)) == 0);
    const OrbisNetId epoll = sceNetEpollCreate("link", 0);
    OrbisNetEpollEvent wanted{};
    wanted.events = ORBIS_NET_EPOLLIN;
    CHECK(sceNetEpollControl(epoll, ORBIS_NET_EPOLL_CTL_ADD, id, &wanted) == 0);

    OrbisNetSockaddrIn peer = local;
    peer.sin_addr = htonl(0x0a010203); // a virtual address: only the server knows who that is
    peer.sin_vport = htons(30001);
    std::vector<u8> sent(60000), got(65536);
    for (size_t i = 0; i < sent.size(); ++i) {
        sent[i] = static_cast<u8>(i * 7 + (i >> 8));
    }
    for (const u32 size : {14u, 1200u, 9000u, 20000u, 60000u}) {
        CHECK(sceNetSendto(id, sent.data(), size, 0, reinterpret_cast<OrbisNetSockaddr*>(&peer),
                           sizeof(peer)) == static_cast<int>(size));
        OrbisNetEpollEvent events[4]{};
        const int ready = sceNetEpollWait(epoll, events, 4, 2'000'000);
        CHECK(ready == 1);
        if (ready != 1) {
            continue; // reading would wait for good
        }
        OrbisNetSockaddrIn from{};
        u32 length = sizeof(from);
        const int rc = sceNetRecvfrom(id, got.data(), got.size(), 0,
                                      reinterpret_cast<OrbisNetSockaddr*>(&from), &length);
        CHECK(rc == static_cast<int>(size) && std::memcmp(got.data(), sent.data(), size) == 0);
        CHECK(from.sin_addr == peer.sin_addr && from.sin_vport == peer.sin_vport);
        CHECK(sceNetEpollWait(epoll, events, 4, 0) == 0);
    }
    CHECK(server.largest == 60000u);
    CHECK(sceNetEpollDestroy(epoll) == 0);
    CHECK(sceNetSocketClose(id) == 0);
    std::printf("link: %d hello(s), %d frames there and back, up to %zu bytes\n",
                server.hellos.load(), server.frames.load(), server.largest.load());
}

// shadNet's reader thread joins and leaves rooms while the connect thread walks the room's peers
// every 5 ms and the game asks for a member's connection.
void TestRoomsAcrossThreads() {
    namespace Matching = Libraries::Np::NpMatching2;
    Matching::OrbisNpMatching2ContextId id = 0;
    CHECK(Matching::ContextManager::Instance().CreateContext(nullptr, 0, &id) == 0);
    Matching::ContextObject& context = *Matching::ContextManager::Instance().Get(id);

    shadnet::CreateJoinRoomResponse room;
    room.mutable_room_data()->set_room_id(1);
    room.set_me_member_id(1);
    room.set_owner_member_id(2);
    for (int member = 1; member <= 8; ++member) {
        auto* added = room.add_members();
        added->set_member_id(member);
        added->set_npid("member" + std::to_string(member));
        if (member != 8) { // the last one's address is not known yet
            added->set_addr("10.0.0." + std::to_string(member));
            added->set_port(3658);
        }
    }
    shadnet::LeaveRoomReply leave;
    leave.set_room_id(1);

    const auto join = [&] {
        std::scoped_lock rooms{Matching::RoomsMutex()};
        Matching::BuildCreateJoinRoomPayload(context, room);
        Matching::StartMatching2SignalingForRoomPeers(context, 1);
    };
    join();
    {
        std::scoped_lock queue{Matching::g_state.queue_mutex};
        CHECK(Matching::g_state.pending_events.size() == 6); // members 2 to 7 are connected
        Matching::g_state.pending_events.clear();
    }

    Matching::StartMatching2ConnectThread();
    std::atomic<bool> stop{false};
    std::thread game([&] {
        while (!stop) {
            Matching::OrbisNpMatching2SignalingConnectionInfo info{};
            for (u16 member = 2; member <= 8; ++member) {
                Matching::FillMatching2ConnectionInfo(
                    context, 1, member, Matching::ORBIS_NP_MATCHING2_SIGNALING_CONN_INFO_PEER_ADDR,
                    &info, false);
            }
        }
    });
    int joins = 0;
    for (const auto end = Clock::now() + std::chrono::milliseconds(1500); Clock::now() < end;) {
        join();
        ++joins;
        std::scoped_lock rooms{Matching::RoomsMutex()};
        Matching::BuildLeaveRoomPayload(context, leave);
        std::scoped_lock queue{Matching::g_state.queue_mutex};
        Matching::g_state.pending_events.clear();
    }
    stop = true;
    game.join();
    Matching::StopMatching2ConnectThread();
    CHECK(context.peers.empty() && context.room_cache.empty());
    CHECK(Matching::ContextManager::Instance().Destroy(id));
    std::printf("rooms: %d joins and leaves under two readers\n", joins);
}

} // namespace

extern "C" __attribute__((visibility("default"))) int test_network(int, char**) {
    TestReadiness();
    TestServerLink();
    TestRoomsAcrossThreads();
    if (failures != 0) {
        std::printf("network: %d check(s) failed\n", failures);
        return 1;
    }
    std::puts("network: ok");
    return 0;
}
