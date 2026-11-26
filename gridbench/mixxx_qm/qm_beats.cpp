// What Mixxx 2.5's AnalyzerQueenMaryBeats does (src/analyzer/plugins/analyzerqueenmarybeats.cpp
// plus the DownmixAndOverlapHelper in buffering_utils.cpp), built against Mixxx's bundled
// lib/qm-dsp, without Qt.
//
// Usage: qm_beats SAMPLE_RATE < mono.f32le > beats.txt
// Input: raw mono float32 samples (Mixxx downmixes stereo as (L+R)/2 before analysis).
// Output: one beat position per line, in frames (samples) from the start of the track,
// exactly as Mixxx hands them to BeatFactory::makePreferredBeats.
#include <dsp/onsets/DetectionFunction.h>
#include <dsp/tempotracking/TempoTrackV2.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace {

constexpr float kStepSecs = 0.01161f;
constexpr int kMaximumBinSizeHz = 50;

DFConfig makeDetectionFunctionConfig(int stepSizeFrames, int windowSize) {
    DFConfig config;
    config.DFType = DF_COMPLEXSD;
    config.stepSize = stepSizeFrames;
    config.frameLength = windowSize;
    config.dbRise = 3;
    config.adaptiveWhitening = false;
    config.whiteningRelaxCoeff = -1;
    config.whiteningFloor = -1;
    return config;
}

// mixxx::DownmixAndOverlapHelper, fed mono samples.
class OverlapHelper {
  public:
    OverlapHelper(size_t windowSize, size_t stepSize, DetectionFunction& df, std::vector<double>& out)
            : m_buffer(windowSize, 0.0),
              m_windowSize(windowSize),
              m_stepSize(stepSize),
              // the first frame is centered in the FFT window
              m_bufferWritePosition(windowSize / 2),
              m_df(df),
              m_out(out) {
    }

    void process(const float* pInput, size_t numInputFrames) {
        size_t inRead = 0;
        while (inRead < numInputFrames) {
            const size_t numFrames = std::min(numInputFrames - inRead, m_windowSize - m_bufferWritePosition);
            for (size_t i = 0; i < numFrames; ++i) {
                m_buffer[m_bufferWritePosition + i] = pInput ? static_cast<double>(pInput[inRead + i]) : 0.0;
            }
            m_bufferWritePosition += numFrames;
            inRead += numFrames;
            if (m_bufferWritePosition == m_windowSize) {
                m_out.push_back(m_df.processTimeDomain(m_buffer.data()));
                for (size_t i = 0; i < m_windowSize - m_stepSize; ++i) {
                    m_buffer[i] = m_buffer[i + m_stepSize];
                }
                m_bufferWritePosition -= m_stepSize;
            }
        }
    }

    void finalize() {
        const size_t framesToFillWindow = m_windowSize - m_bufferWritePosition;
        process(nullptr, std::max(framesToFillWindow, m_windowSize / 2 - 1));
    }

  private:
    std::vector<double> m_buffer;
    size_t m_windowSize;
    size_t m_stepSize;
    size_t m_bufferWritePosition;
    DetectionFunction& m_df;
    std::vector<double>& m_out;
};

} // namespace

int main(int argc, char** argv) {
    if (argc != 2 || std::atoi(argv[1]) <= 0) {
        std::fprintf(stderr, "usage: %s SAMPLE_RATE < mono.f32le\n", argv[0]);
        return 2;
    }
    const unsigned sampleRate = static_cast<unsigned>(std::atoi(argv[1]));
    const int stepSizeFrames = static_cast<int>(sampleRate * kStepSecs);
    const int windowSize = MathUtilities::nextPowerOfTwo(static_cast<int>(sampleRate / kMaximumBinSizeHz));

    DetectionFunction detectionFunction(makeDetectionFunctionConfig(stepSizeFrames, windowSize));
    std::vector<double> detectionResults;
    OverlapHelper helper(windowSize, stepSizeFrames, detectionFunction, detectionResults);

    // Mixxx reads in chunks of 4096 frames; chunking does not change the result.
    std::vector<float> chunk(4096);
    size_t n;
    while ((n = std::fread(chunk.data(), sizeof(float), chunk.size(), stdin)) > 0) {
        helper.process(chunk.data(), n);
    }
    helper.finalize();

    int nonZeroCount = static_cast<int>(detectionResults.size());
    while (nonZeroCount > 0 && detectionResults[nonZeroCount - 1] <= 0.0) {
        --nonZeroCount;
    }
    std::vector<double> df;
    std::vector<double> beatPeriod;
    std::vector<double> tempi;
    // skip the first 2 results, as Mixxx (and the VAMP plugin) does
    for (int i = 2; i < nonZeroCount; ++i) {
        df.push_back(detectionResults[i]);
        beatPeriod.push_back(0.0);
    }
    if (df.empty()) {
        return 0;
    }

    TempoTrackV2 tt(static_cast<float>(sampleRate), stepSizeFrames);
    tt.calculateBeatPeriod(df, beatPeriod, tempi);
    std::vector<double> beats;
    tt.calculateBeats(df, beatPeriod, beats);

    for (double beat : beats) {
        // Mixxx adds half a step: the beat is detected between two steps.
        std::printf("%.17g\n", beat * stepSizeFrames + stepSizeFrames / 2);
    }
    return 0;
}
