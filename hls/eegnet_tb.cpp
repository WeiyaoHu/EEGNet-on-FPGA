// eegnet_tb.cpp
// C-simulation testbench: run the fixed-point network on the test vectors and
// compare with the float model and the true labels.
//   tb_data/tb_input_features.dat      16500 INT8 values per line (h*W + w)
//   tb_data/tb_output_predictions.dat  4 float softmax values per line
//   tb_data/tb_labels.dat              label 0..3 per line

#include "eegnet.h"
#include <iostream>
#include <fstream>
#include <sstream>
#include <string>

static int argmax4(const float* v) {
    int b = 0; for (int i = 1; i < NCLASS; i++) if (v[i] > v[b]) b = i; return b;
}
template<typename T>
static int argmax4t(T* v) {
    int b = 0; for (int i = 1; i < NCLASS; i++) if (v[i] > v[b]) b = i; return b;
}

int main() {
    std::ifstream fin("tb_data/tb_input_features.dat");
    std::ifstream fpr("tb_data/tb_output_predictions.dat");
    std::ifstream flb("tb_data/tb_labels.dat");
    if (!fin.is_open() || !fpr.is_open()) {
        std::cout << "ERROR: 找不到 tb_data 测试向量\n";
        return 1;
    }
    bool have_labels = flb.is_open();

    std::string iline, pline, lline;
    int n = 0, agree = 0, correct_hls = 0, correct_golden = 0;

    while (std::getline(fin, iline) && std::getline(fpr, pline)) {
        static in_t input[H * W];
        std::stringstream iss(iline);
        for (int i = 0; i < H * W; i++) { int x; iss >> x; input[i] = (in_t)x; }
        // float model output
        float gp[NCLASS];
        std::stringstream pss(pline);
        for (int i = 0; i < NCLASS; i++) pss >> gp[i];
        // true label
        int label = -1;
        if (have_labels && std::getline(flb, lline)) { std::stringstream ls(lline); ls >> label; }

        result_t logits[NCLASS];
        eegnet(input, logits);

        int p_hls    = argmax4t(logits);
        int p_golden = argmax4(gp);
        if (p_hls == p_golden) agree++;
        if (label >= 0) {
            if (p_hls == label) correct_hls++;
            if (p_golden == label) correct_golden++;
        }
        n++;
        if (n <= 10)
            std::cout << "trial " << n << ": HLS=" << p_hls
                      << " golden=" << p_golden
                      << (label >= 0 ? (" true=" + std::to_string(label)) : "")
                      << ((p_hls == p_golden) ? "" : "  <-- mismatch") << "\n";
    }

    std::cout << "\n==== 汇总 (" << n << " trial) ====\n";
    std::cout << "HLS 与浮点模型预测一致率: " << (100.0 * agree / n) << "%\n";
    if (have_labels) {
        std::cout << "浮点模型准确率: " << (100.0 * correct_golden / n) << "%\n";
        std::cout << "HLS 定点准确率: " << (100.0 * correct_hls / n) << "%\n";
    }
    return 0;
}
