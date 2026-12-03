#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "velora/core/clock_follower.hpp"
#include "velora/core/param_events.hpp"
#include "velora/core/spsc_queue.hpp"
#include "velora/core/ump.hpp"
#include "velora/ports/midi_input.hpp"

namespace velora::host {

// A normalised UMP note event stamped with host time (ns) when it arrived at the adapter.
struct StampedUmp {
  core::Ump ump{};
  std::uint64_t host_ns = 0;
  ports::MidiPortKind port = ports::MidiPortKind::kUsb;  // Story 7.7: the input port kind it arrived on (stamped with the arrival time, on the input edge thread)
};

// MIDI thread (single producer) -> audio thread (single consumer).
using HostEventQueue = core::SpscQueue<StampedUmp, 1024>;

// Lock-free queue for 64-bit SysEx UMP packets (MIDI input thread -> control thread).
using SysexPacketQueue = core::SpscQueue<core::Ump, 4096>;

// A MIDI Program Change with the Bank Select (CC0/CC32) last seen on its channel (MIDI input thread -> control thread).
struct ProgramChangeEvent {
  std::uint8_t channel = 0;   // 0..15
  std::uint8_t program = 0;   // 0..127
  std::uint16_t bank = 0;     // (CC0 << 7) | CC32
  bool bank_valid = false;    // a Bank Select was seen on this channel (or the MIDI 2.0 bank-valid bit was set)
};
using ProgramChangeQueue = core::SpscQueue<ProgramChangeEvent, 256>;

// Scale a 7-bit MIDI 1.0 velocity to 16 bits (bit-repeat, 127 -> 65535, 0 -> 0).
constexpr std::uint32_t scale_velocity_7_to_16(std::uint32_t v) noexcept {
  v &= 0x7F;
  return v == 0 ? 0 : ((v << 9) | (v << 2) | (v >> 5));
}

// Words in a UMP packet of the given message type (0..15).
constexpr std::size_t ump_packet_words(std::uint32_t message_type) noexcept {
  switch (message_type) {
    case 0x3: case 0x4: case 0x8: case 0x9: case 0xA: return 2;
    case 0xB: case 0xC: return 3;
    case 0x5: case 0xD: case 0xE: case 0xF: return 4;
    default: return 1;  // 0x0, 0x1, 0x2, 0x6, 0x7
  }
}

// Normalise the first packet of `words` to a MIDI 2.0 channel-voice note on/off, a control change the
// parameter registry maps (ParamDef::cc) to a performance parameter UMP (channel = part), the sustain pedal, or any other
// control change as the MIDI 2.0 control change itself (Story 5.2: the sample engine's CC crossfades read them).
// Always sets `consumed` (>=1 when count>0). Returns true and fills `out` for those; false for any other message. Velocity-0 policy: a MIDI 1.0 (type 2) note-on with velocity 0 is a
// note-off (MIDI 1.0 convention); a MIDI 2.0 (type 4) note-on with velocity 0 is passed through
// UNCHANGED as a note-on (MIDI 2.0 has real note-offs; the engine treats velocity 0 as minimum).
bool normalise_packet(const std::uint32_t* words, std::size_t count, std::size_t& consumed,
                      core::Ump& out) noexcept;

// Slots of the event queue that only notes and the sustain pedal may use (controller floods stop short of them).
inline constexpr std::size_t kNoteHeadroom = 128;

struct MidiIngestCounters {
  std::atomic<std::uint64_t> notes{0};          // note on/off events queued
  std::atomic<std::uint64_t> params{0};         // mapped control changes queued as parameter UMPs
  std::atomic<std::uint64_t> controllers{0};    // control changes the registry does not map (not the pedal), queued as MIDI 2.0 control changes (Story 5.2)
  std::atomic<std::uint64_t> controllers_dropped{0};  // controllers (and mapped parameter events) shed because the queue had only note headroom left
  std::atomic<std::uint64_t> sysex_packets{0};  // 64-bit SysEx UMP packets queued for control thread
  std::atomic<std::uint64_t> sysex_dropped{0};  // SysEx packets dropped because sysex queue was full
  std::atomic<std::uint64_t> program_changes{0};          // Program Changes queued for the control thread (only with a program change queue attached)
  std::atomic<std::uint64_t> program_changes_dropped{0};  // Program Changes dropped because that queue was full
  std::atomic<std::uint64_t> ignored{0};        // messages that are not notes, controllers, pedal or sysex (or truncated packets)
  std::atomic<std::uint64_t> queue_full{0};     // dropped because the audio side is behind
  std::atomic<std::uint64_t> clock_forwarded{0};  // Story 7.7: realtime clock messages (F8 / FA / FB / FC) of the selected port, queued for the follower
  std::atomic<std::uint64_t> clock_dropped_group{0};  // selected-port clock in a group other than 0 (multi-cable devices would double the rate)
  std::atomic<std::uint64_t> clock_dropped_full{0};   // Timing Clock shed because the queue had only note headroom left
  std::atomic<std::uint64_t> clock_dropped{0};    // Story 7.7: realtime clock messages of the other port (or any, with Internal) that were ignored
};

// UmpSink that normalises, stamps and queues events. Runs on the MIDI adapter thread.
class MidiIngest final : public ports::UmpSink {
 public:
  explicit MidiIngest(HostEventQueue& q, SysexPacketQueue* sysex_q = nullptr) noexcept
      : queue_(q), sysex_queue_(sysex_q) {}
  void on_ump(const std::uint32_t* words, std::size_t count, std::uint64_t host_ns) noexcept override {
    on_ump_port(ports::MidiPortKind::kUsb, words, count, host_ns);
  }
  void on_ump_port(ports::MidiPortKind port, const std::uint32_t* words, std::size_t count, std::uint64_t host_ns) noexcept override;

  // Story 7.7: the clock source in force. With kDin only DIN clock (0xF8 / 0xFA / 0xFB / 0xFC) is forwarded, with kUsb only USB clock, with kInternal none; clock of
  // another port is dropped and counted. Notes and controllers of both ports always pass. Any thread (the control thread sets it, the input thread reads it).
  void set_clock_source(core::ClockSource s) noexcept { clock_source_.store(s, std::memory_order_release); }
  core::ClockSource clock_source() const noexcept { return clock_source_.load(std::memory_order_acquire); }
  const MidiIngestCounters& counters() const noexcept { return counters_; }
  std::uint64_t last_stamp_ns() const noexcept { return last_stamp_ns_.load(std::memory_order_relaxed); }

  void set_sysex_queue(SysexPacketQueue* q) noexcept { sysex_queue_ = q; }
  SysexPacketQueue* sysex_queue() const noexcept { return sysex_queue_; }

  // Program Change (+ Bank Select) goes to this queue for the control thread, never to the audio queue. Without one a Program Change is counted as ignored.
  void set_program_change_queue(ProgramChangeQueue* q) noexcept { pc_queue_ = q; }
  ProgramChangeQueue* program_change_queue() const noexcept { return pc_queue_; }

 private:
  bool route_program_change(std::uint32_t mt, const std::uint32_t* words) noexcept;
  HostEventQueue& queue_;
  SysexPacketQueue* sysex_queue_{nullptr};
  ProgramChangeQueue* pc_queue_{nullptr};
  std::uint8_t bank_msb_[16]{}, bank_lsb_[16]{};
  bool bank_seen_[16]{};
  MidiIngestCounters counters_;
  std::atomic<core::ClockSource> clock_source_{core::ClockSource::kInternal};
  std::atomic<std::uint64_t> last_stamp_ns_{0};
};

}  // namespace velora::host
