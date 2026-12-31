// eegnet.cpp
// Conv1 broadcasts one input sample to eight output channels per tap.

#include "eegnet.h"
#include "weights.h"
#include <cmath>

// ELU: x>0 ? x : exp(x)-1   (alpha=1)
static data_t elu(acc_t x) {
#pragma HLS INLINE
    if (x > (acc_t)0) return (data_t)x;
    float e = expf((float)x);
    return (data_t)(e - 1.0f);
}

// ---- Conv1 (1,125) + depthwise (22,1) x2, fused, one time column at a time ----
// Depthwise at time w needs only the 22x8 conv1 outputs of column w, so a
// 22x8 column buffer replaces the full 22x750x8 conv1 output (BRAM 117% -> 14%).
// Output channel co = ci*2 + m, followed by ELU.
static void conv1_depthwise(in_t input[H * W], data_t dw_out[W][DW_CH]) {
#pragma HLS ARRAY_PARTITION variable=conv1_w complete dim=2
    for (int w = 0; w < W; w++) {
        // 1) conv1 for column w -> col[22][8]
        data_t col[H][F1];
#pragma HLS ARRAY_PARTITION variable=col complete dim=2
        for (int h = 0; h < H; h++) {
            acc_t sums[F1];
#pragma HLS ARRAY_PARTITION variable=sums complete dim=1
            init_channels: for (int co = 0; co < F1; co++) {
#pragma HLS UNROLL
                sums[co] = conv1_b[co];
            }
            conv1_taps: for (int kw = 0; kw < KW1; kw++) {
#pragma HLS PIPELINE II=1
                const int iw = w - PAD1 + kw;
                const in_t sample = (iw >= 0 && iw < W) ? input[h * W + iw] : in_t(0);
                conv1_channels: for (int co = 0; co < F1; co++) {
#pragma HLS UNROLL
                    sums[co] += ap_fixed<8, 8>(sample) * conv1_w[kw][co];
                }
            }
            store_channels: for (int co = 0; co < F1; co++) {
#pragma HLS UNROLL
                col[h][co] = (data_t)sums[co];
            }
        }
        // 2) depthwise over the 22 rows -> 16 channels, ELU
        for (int ci = 0; ci < F1; ci++) {
            for (int m = 0; m < 2; m++) {
                int co = ci * 2 + m;
                acc_t acc = (acc_t)dw_b[co];
                for (int kh = 0; kh < H; kh++)
                    acc += col[kh][ci] * dw_w[kh][ci][m];
                dw_out[w][co] = elu(acc);
            }
        }
    }
}

// ---- AvgPool(1,4) ----
static void pool1(data_t dw_out[W][DW_CH], data_t p1_out[W4][DW_CH]) {
    for (int wo = 0; wo < W4; wo++) {
        for (int c = 0; c < DW_CH; c++) {
            acc_t s = 0;
            for (int k = 0; k < POOL1; k++)
                s += (acc_t)dw_out[wo * POOL1 + k][c];
            p1_out[wo][c] = (data_t)(s / (acc_t)POOL1);
        }
    }
}

// ---- SeparableConv2D: depthwise (1,16) + pointwise 16->16, ELU ----
static void separable(data_t p1_out[W4][DW_CH], data_t sep_out[W4][DW_CH]) {
    for (int wo = 0; wo < W4; wo++) {
        // depthwise: 16 taps along time per channel
        acc_t dw[DW_CH];
        for (int c = 0; c < DW_CH; c++) {
            acc_t acc = 0;
            for (int kw = 0; kw < KW_SEP; kw++) {
                int iw = wo - PAD_SEP + kw;
                if (iw >= 0 && iw < W4)
                    acc += p1_out[iw][c] * sep_dw_w[kw][c];
            }
            dw[c] = acc;
        }
        // pointwise: 16 -> 16, bias, ELU
        for (int co = 0; co < DW_CH; co++) {
            acc_t acc = (acc_t)sep_b[co];
            for (int ci = 0; ci < DW_CH; ci++)
                acc += dw[ci] * sep_pw_w[ci][co];
            sep_out[wo][co] = elu(acc);
        }
    }
}

// ---- AvgPool(1,8) ----
static void pool2(data_t sep_out[W4][DW_CH], data_t p2_out[W7][DW_CH]) {
    for (int wo = 0; wo < W7; wo++) {
        for (int c = 0; c < DW_CH; c++) {
            acc_t s = 0;
            for (int k = 0; k < POOL2; k++)
                s += (acc_t)sep_out[wo * POOL2 + k][c];
            p2_out[wo][c] = (data_t)(s / (acc_t)POOL2);
        }
    }
}

// ---- Flatten + Dense(368->4) ----
// Flatten order of (1,23,16): idx = w*16 + c, same as Keras
static void dense_layer(data_t p2_out[W7][DW_CH], result_t logits[NCLASS]) {
    for (int o = 0; o < NCLASS; o++) {
        acc_t acc = (acc_t)dense_b[o];
        for (int w = 0; w < W7; w++)
            for (int c = 0; c < DW_CH; c++)
                acc += p2_out[w][c] * dense_w[w * DW_CH + c][o];
        logits[o] = (result_t)acc;
    }
}

// ---- Top level ----
void eegnet(in_t input[H * W], result_t logits[NCLASS]) {
    data_t dw_out[W][DW_CH];        // 750x16; conv1 output is never stored in full
    data_t p1_out[W4][DW_CH];
    data_t sep_out[W4][DW_CH];
    data_t p2_out[W7][DW_CH];

    conv1_depthwise(input, dw_out);
    pool1(dw_out, p1_out);
    separable(p1_out, sep_out);
    pool2(sep_out, p2_out);
    dense_layer(p2_out, logits);
}
