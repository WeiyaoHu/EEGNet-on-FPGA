// eegnet.h
// EEGNet-8,2 for BCI IV 2a subject A01, BatchNorm folded into the convolutions.
//
//   Input (22, 750) INT8, z-scored EEG
//   Conv2D 8 x (1,125) same        -> (22,750,8)
//   DepthwiseConv2D (22,1) x2       -> (1,750,16)
//   ELU + AvgPool(1,4)              -> (1,187,16)
//   SeparableConv2D 16 x (1,16) same-> (1,187,16)
//   ELU + AvgPool(1,8)              -> (1,23,16)
//   Flatten(368) + Dense(4)         -> 4 logits

#ifndef EEGNET_H_
#define EEGNET_H_

#include <ap_fixed.h>
#include <ap_int.h>

// ---- Dimensions ----
#define H        22      // EEG channels
#define W        750     // time samples
#define F1       8       // Conv1 filters
#define KW1      125     // Conv1 temporal kernel
#define PAD1     62      // (125-1)/2  same padding
#define DW_CH    16      // depthwise output channels (8 x depth multiplier 2)
#define POOL1    4
#define W4       187     // 750 / 4 (valid)
#define KW_SEP   16      // separable temporal kernel
#define PAD_SEP  7       // same padding for kernel 16: (16-1)/2
#define POOL2    8
#define W7       23      // 187 / 8 (valid)
#define FLAT     368     // 23 * 16
#define NCLASS   4

// ---- Fixed-point types ----
// The input is raw INT8 from the UART; the quantization scale (0.0301) is folded
// into the conv1 weights, so input * conv1_w == dequantized input * original weight.
typedef ap_int<8>        in_t;
typedef ap_fixed<18, 8>  data_t;    // activations, range +-128
typedef ap_fixed<16, 4>  weight_t;  // weights, |w| < 2.2
typedef ap_fixed<20, 2>  w1_t;      // conv1 weights after scale folding, |w| < 0.07
typedef ap_fixed<32, 12> acc_t;
typedef ap_fixed<18, 8>  result_t;

// Top level: INT8 input flattened as h*W + w, 4 logits out
void eegnet(in_t input[H * W], result_t logits[NCLASS]);

#endif
