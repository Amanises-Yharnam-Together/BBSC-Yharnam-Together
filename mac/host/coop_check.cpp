// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// coop-check: one simulated game against a co-op server, to see that a host works without starting
// Bloodborne (mac/host/e2e.py runs two). It speaks the link with the game's own code
// (emulator net_link.h, coop/coop_stream.h, coop/rpc_tunnel.h), not a copy of it: the hello that
// signs in and makes the account, the tunnel to shadNet's TCP port, the lobby, a team, Ready,
// Start, the team's world, and game packets to its teammate through the server.
//
// Each step is a JSON line on stdout; the exit code is 0 only when all of the mode's steps
// happened. The secret comes from a file, never from the command line.
#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <map>
#include <random>
#include <set>
#include <string>
#include <vector>

#include "core/libraries/network/net_link.h"
#include "coop/build_fingerprint.h"
#include "coop/coop_messages.h"
#include "coop/coop_stream.h"
#include "coop/game_link.h"
#include "coop/rpc_tunnel.h"

using namespace BloodborneCoop;
namespace Link = Libraries::Net::Link;

namespace {

constexpr u32 TestMap = 0x18010000; // Central Yharnam
constexpr u32 PacketsWanted = 60;   // of the teammate's, through the server

s64 NowMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
               std::chrono::steady_clock::now().time_since_epoch())
        .count();
}

std::string Quoted(std::string_view text) {
    std::string out = "\"";
    for (const char c : text) {
        if (c == '"' || c == '\\') {
            out += '\\';
            out += c;
        } else if (static_cast<unsigned char>(c) < 0x20) {
            char code[8];
            std::snprintf(code, sizeof(code), "\\u%04x", c);
            out += code;
        } else {
            out += c;
        }
    }
    return out + "\"";
}

using Values = std::vector<std::pair<std::string, std::string>>; // name, JSON value

std::string Hex(std::string_view text) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out;
    for (const char c : text) {
        out += digits[static_cast<u8>(c) >> 4];
        out += digits[static_cast<u8>(c) & 15];
    }
    return out;
}

std::optional<LinkAuth::Key> KeyOf(std::string_view hex) {
    LinkAuth::Key key{};
    if (hex.size() != key.size() * 2 || hex.find_first_not_of("0123456789abcdef") != hex.npos) {
        return std::nullopt;
    }
    for (size_t i = 0; i < key.size(); ++i) {
        key[i] = static_cast<u8>(std::stoi(std::string{hex.substr(i * 2, 2)}, nullptr, 16));
    }
    return key;
}

struct Settings {
    std::string server = "127.0.0.1";
    int port = 31314;
    std::string mode = "link"; // link, leader, member
    std::string id;
    std::string secret;
    std::string teammate;
    std::string server_key; // empty: the first one is taken, as the game does
    int seconds = 30;
    BuildFingerprint build;
};

class Game {
public:
    explicit Game(Settings given)
        : settings{std::move(given)}, member{Hex(settings.id)}, mate{Hex(settings.teammate)},
          stream{settings.id, Instance()}, tunnel{settings.id, Instance()} {}

    int Run() {
        fd = ::socket(AF_INET, SOCK_DGRAM, 0);
        sockaddr_in to{};
        to.sin_family = AF_INET;
        to.sin_port = htons(static_cast<u16>(settings.port));
        // Connected: only the server's datagrams come in, as in the game (TakesDatagramFrom).
        if (fd < 0 || inet_pton(AF_INET, settings.server.c_str(), &to.sin_addr) != 1 ||
            ::connect(fd, reinterpret_cast<sockaddr*>(&to), sizeof(to)) != 0) {
            std::fprintf(stderr, "no UDP socket to %s:%d\n", settings.server.c_str(),
                         settings.port);
            return 2;
        }
        if (!settings.server_key.empty()) {
            const auto key = KeyOf(settings.server_key);
            if (!key) {
                std::fprintf(stderr, "--server-key takes 64 hex digits\n");
                return 2;
            }
            auth.Pin(*key);
        }
        started_ms = NowMs();
        const s64 end_ms = started_ms + settings.seconds * 1000;
        while (NowMs() < end_ms && !over) {
            pollfd wait{fd, POLLIN, 0};
            if (::poll(&wait, 1, 10) > 0) {
                Receive();
            }
            Tick(NowMs());
        }
        ::close(fd);
        if (!over) {
            Say("timed_out", {{"waiting_for", Quoted(WaitingFor())}});
        }
        return done ? 0 : 1;
    }

private:
    static u32 Instance() {
        static std::random_device device;
        return device() | 1u;
    }

    void Say(std::string_view event, const Values& values = {}) {
        std::string line = "{\"event\": " + Quoted(event) + ", \"id\": " + Quoted(settings.id) +
                           ", \"ms\": " + std::to_string(NowMs() - started_ms);
        for (const auto& [name, value] : values) {
            line += ", " + Quoted(name) + ": " + value;
        }
        std::printf("%s}\n", line.c_str());
        std::fflush(stdout);
    }

    std::string WaitingFor() const {
        return !welcomed        ? "the server's welcome"
               : !rpc_answered  ? "shadNet through the link's tunnel"
               : !lobby_seen    ? "the teammate in the lobby"
               : team.empty()   ? "the team"
               : party.empty()  ? "the hunt's start"
               : !in_world      ? "the team's world"
               : !kill_seen     ? "the leader's kill in the world log"
                                : "the teammate's game packets";
    }

    void Send(const std::vector<u8>& datagram) {
        [[maybe_unused]] const auto sent = ::send(fd, datagram.data(), datagram.size(), 0);
    }
    void SendSealed(std::vector<u8> datagram) {
        if (const auto sealed = Link::Sealed(auth, std::move(datagram))) {
            Send(*sealed);
        }
    }
    void SendCoop(const bbcoop::Envelope& envelope) {
        stream.Send(EncodeEnvelope(envelope), NowMs());
    }
    void SendRequest(bbcoop::TeamRequest::Action action,
                     const std::function<void(bbcoop::TeamRequest&)>& fill = {}) {
        bbcoop::Envelope envelope;
        envelope.mutable_team_request()->set_action(action);
        if (fill) {
            fill(*envelope.mutable_team_request());
        }
        SendCoop(envelope);
    }

    void SayHello(s64 now_ms) {
        last_hello_ms = now_ms;
        LinkAuth::Key fresh;
        std::random_device device;
        for (u8& byte : fresh) {
            byte = static_cast<u8>(device());
        }
        Send(Link::HelloDatagram(auth, settings.id, EncodeBuildFingerprint(settings.build),
                                 settings.secret, fresh));
    }

    void Tick(s64 now_ms) {
        if (Link::HelloDue(welcomed, last_hello_ms, false, now_ms)) {
            SayHello(now_ms);
        }
        if (!welcomed) {
            return;
        }
        if (const auto ping = pings.Due(now_ms)) {
            SendSealed(Link::Encode(Link::Kind::Ping, *ping));
        }
        if (settings.mode == "link") {
            if (rpc_answered) {
                Finish();
            }
        } else if (party.empty()) {
            Lobby(now_ms);
        } else if (in_world) {
            Play(now_ms);
        }
        for (const std::vector<u8>& body : stream.Flush(now_ms)) {
            SendSealed(Link::EncodeCoop(body));
        }
        for (const std::vector<u8>& body : tunnel.Flush(now_ms)) {
            SendSealed(Link::EncodeRpc(body));
        }
    }

    bool Leader() const {
        return settings.mode == "leader";
    }

    // Requests go again every second until they stand.
    void Lobby(s64 now_ms) {
        if (!lobby_seen || now_ms < next_lobby_ms) {
            return;
        }
        next_lobby_ms = now_ms + 1000;
        if (Leader() && team.empty()) {
            SendRequest(bbcoop::TeamRequest::CREATE);
        } else if (Leader() && team_members < 2) {
            SendRequest(bbcoop::TeamRequest::INVITE, [&](auto& r) { r.set_member(mate); });
        } else if (!Leader() && team.empty() && !invite.empty()) {
            SendRequest(bbcoop::TeamRequest::ACCEPT, [&](auto& r) { r.set_team(invite); });
        } else if (team_members == 2 && !ready) {
            SendRequest(bbcoop::TeamRequest::READY,
                        [&](auto& r) { r.set_character("Hunter " + settings.id); });
        } else if (Leader() && all_ready) {
            SendRequest(bbcoop::TeamRequest::START);
        }
    }

    void Play(s64 now_ms) {
        if (now_ms >= next_report_ms) {
            next_report_ms = now_ms + 500;
            bbcoop::Envelope where;
            where.mutable_map()->set_map(TestMap);
            SendCoop(where);
            bbcoop::Envelope alive;
            alive.mutable_vitals()->set_map(TestMap);
            alive.mutable_vitals()->set_vital(1);
            alive.mutable_vitals()->set_hp(800);
            alive.mutable_vitals()->set_max(1000);
            SendCoop(alive);
            if (Leader() && !kill_seen) {
                bbcoop::Envelope envelope;
                bbcoop::KillProposal& kills = *envelope.mutable_kills();
                kills.set_epoch(epoch);
                kills.set_run(1);
                kills.set_number(++kills_number);
                kills.add_kills()->set_map(TestMap);
                kills.mutable_kills(0)->add_handles(KilledEnemy);
                SendCoop(envelope);
            }
        }
        if (now_ms >= next_packet_ms) {
            next_packet_ms = now_ms + 33;
            SendGamePacket();
        }
        if (kill_seen && packets >= PacketsWanted && finish_ms == 0) {
            Say("played", {{"packets_received", std::to_string(packets)},
                           {"packets_sent", std::to_string(packets_sent)},
                           {"packets_lost", std::to_string(packets_lost)}});
            finish_ms = now_ms + 1500; // the teammate still needs this game's packets
        }
        if (finish_ms != 0 && now_ms >= finish_ms) {
            Finish();
        }
    }

    // A game packet as p2p_sockets.cpp frames it: the signaling vports, "SHAD", the kind, a game
    // link frame of {channel, size, bytes}.
    void SendGamePacket() {
        std::vector<u8> packet;
        GameLinkDetail::Put(packet, u32{0x06}); // a hunter's own state
        GameLinkDetail::Put(packet, u32{96});
        GameLinkDetail::Put(packet, ++packets_sent);
        packet.resize(8 + 96, 0x5A);
        GameFrame frame;
        frame.sender = settings.id;
        frame.instance = 1;
        frame.entries.push_back({PacketClass::Unreliable, 0, std::move(packet)});
        std::vector<u8> body{0x0e, 0x4a, 0x0e, 0x4a, 'S', 'H', 'A', 'D', GamePacketsType};
        const std::vector<u8> payload = EncodeGameFrame(frame);
        body.insert(body.end(), payload.begin(), payload.end());
        const auto to = Link::VirtualAddressOf(settings.teammate);
        SendSealed(Link::EncodeData(htonl(to.ipv4), htons(to.port), body));
    }

    void Receive() {
        u8 buffer[65536];
        const auto size = ::recv(fd, buffer, sizeof(buffer), 0);
        if (size <= 0) {
            return;
        }
        const std::span<const u8> datagram{buffer, static_cast<size_t>(size)};
        const auto kind = Link::KindOf(datagram);
        if (!kind) {
            return;
        }
        if (*kind == Link::Kind::Cookie) {
            LinkAuth::Key key{};
            if (const auto cookie = Link::DecodeCookie(datagram, nullptr, &key);
                cookie && !welcomed) {
                if (auth.TakeCookie(*cookie, key)) {
                    SayHello(NowMs());
                } else if (!other_key) {
                    other_key = true;
                    Say("other_key", {{"server_key", Quoted(LinkAuth::HexOf(key))}});
                }
            }
            return;
        }
        const auto opened = Link::Opened(auth, datagram);
        if (!opened) {
            return;
        }
        switch (*kind) {
        case Link::Kind::Welcome:
            if (const auto welcome = Link::DecodeWelcome(*opened)) {
                OnWelcome(*welcome);
            }
            break;
        case Link::Kind::Coop:
            if (const auto body = Link::DecodeCoop(*opened)) {
                for (const std::vector<u8>& message : stream.Receive(*body, NowMs())) {
                    if (const auto envelope = DecodeEnvelope(message)) {
                        Take(*envelope);
                    }
                }
            }
            break;
        case Link::Kind::Rpc:
            if (const auto body = Link::DecodeRpc(*opened)) {
                for (const RpcTunnel::Event& event : tunnel.Receive(*body, NowMs())) {
                    // shadNet speaks first: its ServerInfo packet (protocol.h, type 3).
                    if (event.kind == RpcTunnel::Event::Kind::Data && !rpc_answered &&
                        !event.bytes.empty() && event.bytes[0] == 3) {
                        rpc_answered = true;
                        Say("shadnet_answers", {{"bytes", std::to_string(event.bytes.size())}});
                    }
                }
            }
            break;
        case Link::Kind::Data:
            if (const auto data = Link::DecodeData(*opened)) {
                TakePacket(*data);
            }
            break;
        default:
            break;
        }
    }

    void OnWelcome(const Link::Welcome& welcome) {
        if (welcomed) {
            return;
        }
        if (!welcome.accepted) {
            Say("refused", {{"text", Quoted(welcome.text)}});
            over = true;
            return;
        }
        welcomed = true;
        const auto learned = auth.TakeLearned();
        Say("linked", {{"warning", Quoted(welcome.text)},
                       {"server_key", Quoted(learned ? LinkAuth::HexOf(*learned)
                                                     : settings.server_key)}});
        tunnel.Open(NowMs());
        bbcoop::Envelope envelope;
        envelope.mutable_lobby_hello()->set_protocol(CoopProtocol);
        envelope.mutable_lobby_hello()->set_member(member);
        envelope.mutable_lobby_hello()->set_name(settings.id);
        SendCoop(envelope);
    }

    void Take(const bbcoop::Envelope& envelope) {
        if (envelope.has_lobby_state()) {
            TakeLobby(envelope.lobby_state());
        } else if (envelope.has_team_start() && party.empty()) {
            party = envelope.team_start().party();
            Say("hunt_started", {{"host_is_leader",
                                  envelope.team_start().host() == (Leader() ? member : mate)
                                      ? "true"
                                      : "false"}});
            bbcoop::Envelope hello;
            hello.mutable_hello()->set_protocol(CoopProtocol);
            hello.mutable_hello()->set_party(party);
            hello.mutable_hello()->set_member(member);
            hello.mutable_hello()->set_run(1);
            hello.mutable_hello()->set_host(Leader());
            hello.mutable_hello()->set_enemy_owner(true);
            SendCoop(hello);
        } else if (envelope.has_welcome()) {
            if (!envelope.welcome().accepted()) {
                Say("world_refused", {{"text", Quoted(envelope.welcome().text())}});
                over = true;
                return;
            }
            epoch = envelope.welcome().epoch();
            if (!in_world) {
                in_world = true;
                Say("in_world");
            }
        } else if (envelope.has_entries()) {
            epoch = envelope.entries().epoch() != 0 ? envelope.entries().epoch() : epoch;
            for (const bbcoop::Entry& entry : envelope.entries().entries()) {
                if (entry.map() == TestMap && entry.subject() == KilledEnemy && !kill_seen) {
                    kill_seen = true;
                    Say("kill_shared");
                }
            }
        }
    }

    void TakeLobby(const bbcoop::LobbyState& lobby) {
        if (!lobby.notice().empty() && lobby.notice() != notice) {
            Say("lobby_notice", {{"text", Quoted(lobby.notice())}});
        }
        notice = lobby.notice();
        for (const bbcoop::LobbyPlayer& player : lobby.players()) {
            if (player.member() == mate && player.state() != bbcoop::LobbyPlayer::OFFLINE &&
                !lobby_seen) {
                lobby_seen = true;
                Say("sees_teammate", {{"name", Quoted(player.name())}});
            }
        }
        invite.clear();
        for (const bbcoop::TeamInvite& each : lobby.invites()) {
            if (each.from() == mate) {
                invite = each.team();
            }
        }
        if (!lobby.has_team()) {
            return;
        }
        if (team.empty()) {
            team = lobby.team().id();
            Say(Leader() ? "team_made" : "team_joined",
                {{"leader_is_right",
                  lobby.team().leader() == (Leader() ? member : mate) ? "true" : "false"}});
            next_lobby_ms = 0;
        }
        const int before = team_members;
        team_members = lobby.team().members_size();
        all_ready = team_members == 2;
        for (const bbcoop::TeamMember& each : lobby.team().members()) {
            all_ready = all_ready && each.ready();
            if (each.member() == member) {
                ready = each.ready();
            }
        }
        if (all_ready && !said_ready) {
            said_ready = true;
            Say("both_ready");
            next_lobby_ms = 0;
        }
        if (team_members != before) {
            next_lobby_ms = 0;
        }
    }

    void TakePacket(const Link::Data& data) {
        const auto from = Link::VirtualAddressOf(settings.teammate);
        constexpr size_t FrameAt = 9;
        if (data.addr_nbo != htonl(from.ipv4) || data.port_nbo != htons(from.port) ||
            data.frame.size() < FrameAt || std::memcmp(data.frame.data() + 4, "SHAD", 4) != 0) {
            return;
        }
        const auto frame = DecodeGameFrame(data.frame.subspan(FrameAt));
        if (!frame || frame->sender != settings.teammate) {
            return;
        }
        for (const GameFrameEntry& entry : frame->entries) {
            size_t at = 8;
            u32 number = 0;
            if (entry.packet.size() != 8 + 96) {
                continue;
            }
            GameLinkDetail::Get(std::span<const u8>{entry.packet}, at, number);
            if (last_number != 0 && number > last_number + 1) {
                packets_lost += number - last_number - 1;
            }
            last_number = std::max(last_number, number);
            ++packets;
        }
    }

    void Finish() {
        done = true;
        over = true;
        Say("done");
    }

    static constexpr u32 KilledEnemy = 0x10014000;

    Settings settings;
    std::string member; // its board name: the online id in hex, as the games say it
    std::string mate;
    CoopStream stream;
    RpcTunnel tunnel;
    Link::PingMeter pings;
    LinkAuth::Client auth;
    int fd = -1;
    s64 started_ms = 0;
    std::optional<s64> last_hello_ms;
    s64 next_lobby_ms = 0;
    s64 next_report_ms = 0;
    s64 next_packet_ms = 0;
    s64 finish_ms = 0;
    bool welcomed = false;
    bool other_key = false;
    bool rpc_answered = false;
    bool lobby_seen = false;
    bool ready = false;
    bool all_ready = false;
    bool said_ready = false;
    bool in_world = false;
    bool kill_seen = false;
    bool over = false;
    bool done = false;
    std::string team;
    std::string invite;
    std::string party;
    std::string notice;
    int team_members = 0;
    u64 epoch = 0;
    u32 kills_number = 0;
    u32 packets_sent = 0;
    u32 packets = 0;
    u32 packets_lost = 0;
    u32 last_number = 0;
};

int Usage() {
    std::fprintf(stderr,
                 "coop-check --mode link|leader|member --id ID --secret-file FILE\n"
                 "           [--teammate ID] [--server ADDRESS] [--port UDP] [--server-key HEX]\n"
                 "           [--version V] [--field KEY=VALUE]... [--seconds N]\n");
    return 2;
}

} // namespace

int main(int argc, char** argv) {
    Settings settings;
    settings.build.Set("version", "dev");
    settings.build.Set("revision", "coop-check");
    settings.build.Set("protocol", std::to_string(CoopFrameProtocol));
    for (int i = 1; i < argc; i += 2) {
        const std::string name = argv[i];
        if (i + 1 >= argc) {
            return Usage();
        }
        const std::string value = argv[i + 1];
        if (name == "--mode") {
            settings.mode = value;
        } else if (name == "--server") {
            settings.server = value;
        } else if (name == "--port") {
            settings.port = std::atoi(value.c_str());
        } else if (name == "--id") {
            settings.id = value;
        } else if (name == "--teammate") {
            settings.teammate = value;
        } else if (name == "--server-key") {
            settings.server_key = value;
        } else if (name == "--seconds") {
            settings.seconds = std::atoi(value.c_str());
        } else if (name == "--version") {
            settings.build.Set("version", value);
        } else if (name == "--field" && value.find('=') != value.npos) {
            settings.build.Set(value.substr(0, value.find('=')), value.substr(value.find('=') + 1));
        } else if (name == "--secret-file") {
            std::ifstream file{value};
            if (!std::getline(file, settings.secret)) {
                std::fprintf(stderr, "cannot read %s\n", value.c_str());
                return 2;
            }
        } else {
            return Usage();
        }
    }
    const bool alone = settings.mode == "link";
    if (settings.id.empty() || settings.secret.empty() ||
        (!alone && settings.mode != "leader" && settings.mode != "member") ||
        (!alone && settings.teammate.empty())) {
        return Usage();
    }
    return Game{std::move(settings)}.Run();
}
