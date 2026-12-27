// Standalone welle.io adapter for Easy SDR. SPDX-License-Identifier: GPL-2.0-or-later
// Input: unsigned interleaved 2.048 MS/s IQ. Output: length-framed service
// names and stereo signed 16-bit PCM, with no network or direct USB access.
#include "radio-receiver.h"
#include <cstdio>
#include <atomic>
#include <cstring>
#include <map>
#include <mutex>
#include <thread>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {
void send_packet(char kind, uint32_t id, const void* bytes, uint32_t size) {
    static std::mutex output;
    std::lock_guard<std::mutex> guard(output);
    std::fputc(kind, stdout);
    std::fwrite(&id, 4, 1, stdout);
    std::fwrite(&size, 4, 1, stdout);
    std::fwrite(bytes, 1, size, stdout);
    std::fflush(stdout);
}

struct Pipe : InputInterface {
    uint8_t iq[131072];
    int used = 0;
    int available = 0;
    std::atomic<bool> running{true};
    int32_t getSamplesToRead() override {
        if (available < 8192 && running) {
            std::memmove(iq, iq+2*used, 2*available);
            used = 0;
            auto n = std::fread(iq+2*available, 2, 32768, stdin);
            if (!n) running = false;
            available += n;
        }
        return available;
    }
    int32_t getSamples(DSPCOMPLEX* buf, int32_t size) override {
        size = std::min(size, available);
        for (int i=0; i<size; ++i, ++used)
            buf[i] = DSPCOMPLEX((iq[2*used]-127.5f)/128, (iq[2*used+1]-127.5f)/128);
        available -= size;
        return size;
    }
    bool is_ok() override {return running;}
    bool restart() override {return running;}
    void stop() override {}
    void reset() override {}
    void setFrequency(int) override {}
    int getFrequency() const override {return 0;}
    std::vector<DSPCOMPLEX> getSpectrumSamples(int) override {return {};}
    float setGain(int) override {return 0;}
    float getGain() const override {return 0;}
    int getGainCount() override {return 0;}
    void setAgc(bool) override {}
    std::string getDescription() override {return "Pipe";}
};

struct Events : RadioControllerInterface, ProgrammeHandlerInterface {
    void onNewAudio(std::vector<int16_t>&& pcm, int rate, const std::string&) override {
        send_packet('A', rate, pcm.data(), pcm.size()*2);
    }
    void onSNR(float) override {}
    void onFrequencyCorrectorChange(int,int) override {}
    void onSyncChange(char) override {}
    void onSignalPresence(bool) override {}
    void onServiceDetected(uint32_t) override {}
    void onNewEnsemble(uint16_t) override {}
    void onSetEnsembleLabel(DabLabel&) override {}
    void onDateTimeUpdate(const dab_date_time_t&) override {}
    void onFIBDecodeSuccess(bool,const uint8_t*) override {}
    void onNewImpulseResponse(std::vector<float>&&) override {}
    void onConstellationPoints(std::vector<DSPCOMPLEX>&&) override {}
    void onNewNullSymbol(std::vector<DSPCOMPLEX>&&) override {}
    void onTIIMeasurement(tii_measurement_t&&) override {}
    void onMessage(message_level_t,const std::string&,const std::string&) override {}
    void onFrameErrors(int) override {}
    void onRsErrors(bool,int) override {}
    void onAacErrors(int) override {}
    void onNewDynamicLabel(const std::string&) override {}
    void onMOT(const mot_file_t&) override {}
    void onPADLengthError(size_t,size_t) override {}
};
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    const uint32_t wanted = argc>1 ? std::stoul(argv[1]) : 0;
    Events events;
    Pipe input;
    RadioReceiverOptions options;
    // A guard/edge estimate from the host already centres a good signal.
    // Allow coarse acquisition for uncorrected signals and retries.
    options.disableCoarseCorrector = argc > 2;
    options.fftPlacementMethod = FFTPlacementMethod::StrongestPeak;
    RadioReceiver radio(events, input, options);
    radio.restart(false);
    std::map<uint32_t,std::string> names;
    bool playing = false;
    while (input.running) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
        for (const auto& s : radio.getServiceList()) {
            if (!radio.serviceHasAudioComponent(s)) continue;
            auto name = s.serviceLabel.utf8_label();
            auto id = s.serviceId;
            if (name.empty() || !id) continue;
            if (names[id] != name) {
                names[id] = name;
                send_packet('S', id, name.data(), name.size());
            }
            if (!playing && (!wanted || wanted == id) && radio.playSingleProgramme(events, "", s)) {
                playing = true;
                send_packet('P', id, name.data(), name.size());
            }
        }
    }
    radio.stop();
}
