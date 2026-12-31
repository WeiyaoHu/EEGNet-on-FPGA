// Compile the original eegnet.cpp with -Deegnet=baseline and link both models.
// Each worker compares every Nth trial from the same stream sent to the board.
#include "eegnet.h"
#include <cstdlib>
#include <fstream>
#include <iostream>

void baseline(in_t*, result_t*);

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const int first = std::atoi(argv[1]), stride = std::atoi(argv[2]);
    if (first < 0 || first >= stride || stride < 1) return 2;
    std::ifstream frames("frames.bin", std::ios::binary);
    static signed char raw[H * W];
    static in_t input[H * W];
    for (int t = first; t < 281; t += stride) {
        frames.seekg(t * (H * W + 5) + 4);  // Skip AA, ID and label.
        if (!frames.read(reinterpret_cast<char*>(raw), sizeof(raw))) return 3;
        for (int i = 0; i < H * W; ++i) input[i] = raw[i];

        result_t ref[NCLASS], opt[NCLASS];
        baseline(input, ref);
        eegnet(input, opt);
        int best = 0;
        for (int k = 0; k < NCLASS; ++k) {
            if (ref[k] != opt[k]) {
                std::cerr << "Mismatch at trial " << t << ", class " << k << std::endl;
                return 1;
            }
            if (opt[k] > opt[best]) best = k;
        }
        std::cout << t << "," << best << std::endl;
    }
}
