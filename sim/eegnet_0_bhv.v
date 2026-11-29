// eegnet_0_bhv.v
// Behavioral stub of the eegnet_0 HLS IP, for fast simulation of the surrounding RTL.
// Same interface as the real IP (ap_ctrl_hs, input BRAM read port, logits write port):
//   - on ap_start, read the 16500 input bytes (1-cycle read latency)
//   - pred = (sum of signed bytes) mod 4
//   - write a positive logit for class pred and 0 for the others, then pulse ap_done
// The prediction is a deterministic placeholder; tb_top_eegnet.v checks the same formula.
// Use the real IP to check classification (see sim/README.md).

`timescale 1ns/1ps
module eegnet_0 (
    input              ap_clk,
    input              ap_rst,
    input              ap_start,
    output reg         ap_done,
    output reg         ap_idle,
    output             ap_ready,
    // Input BRAM read port (16500 x 8)
    output reg [14:0]  input_r_address0,
    output reg         input_r_ce0,
    input      [7:0]   input_r_q0,
    // logits write port (4 x 32)
    output reg [1:0]   logits_address0,
    output reg         logits_ce0,
    output reg         logits_we0,
    output reg [31:0]  logits_d0
);
    localparam N = 16500;

    localparam S_IDLE = 3'd0, S_RUN = 3'd1, S_WRITE = 3'd2, S_DONE = 3'd3;
    reg [2:0]  st;
    reg [15:0] icnt;          // read addresses issued
    reg [15:0] acnt;          // values accumulated
    reg        ce_d;          // input_r_ce0 delayed one cycle (data follows address)
    reg signed [31:0] acc;
    reg [1:0]  pr;
    reg [1:0]  wi;

    assign ap_ready = ap_done;

    always @(posedge ap_clk) begin
        if (ap_rst) begin
            st <= S_IDLE; ap_done <= 1'b0; ap_idle <= 1'b1;
            input_r_ce0 <= 1'b0; input_r_address0 <= 15'd0;
            logits_ce0 <= 1'b0; logits_we0 <= 1'b0; logits_d0 <= 32'd0;
            icnt <= 0; acnt <= 0; ce_d <= 1'b0; acc <= 0; wi <= 0;
        end else begin
            ap_done    <= 1'b0;
            logits_ce0 <= 1'b0;
            logits_we0 <= 1'b0;
            case (st)
                S_IDLE: begin
                    ap_idle     <= 1'b1;
                    input_r_ce0 <= 1'b0;
                    ce_d        <= 1'b0;
                    if (ap_start) begin
                        ap_idle <= 1'b0;
                        icnt    <= 0;
                        acnt    <= 0;
                        acc     <= 0;
                        st      <= S_RUN;
                    end
                end
                S_RUN: begin
                    // ---- accumulate data returned this cycle ----
                    ce_d <= input_r_ce0;
                    if (ce_d) begin
                        acc  <= acc + $signed(input_r_q0);
                        acnt <= acnt + 1'b1;
                    end
                    // ---- issue read addresses 0..N-1 ----
                    if (icnt < N) begin
                        input_r_address0 <= icnt[14:0];
                        input_r_ce0      <= 1'b1;
                        icnt             <= icnt + 1'b1;
                    end else begin
                        input_r_ce0 <= 1'b0;
                    end
                    // ---- done ----
                    if (acnt == N) begin
                        pr <= acc[1:0];
                        wi <= 0;
                        st <= S_WRITE;
                    end
                end
                S_WRITE: begin
                    // Write the 4 logits over 4 cycles
                    logits_ce0      <= 1'b1;
                    logits_we0      <= 1'b1;
                    logits_address0 <= wi;
                    logits_d0       <= (wi == pr) ? 32'h0001_0000 : 32'h0000_0000;
                    if (wi == 2'd3) st <= S_DONE;
                    else            wi <= wi + 1'b1;
                end
                S_DONE: begin
                    ap_done <= 1'b1;
                    ap_idle <= 1'b1;
                    st      <= S_IDLE;
                end
                default: st <= S_IDLE;
            endcase
        end
    end
endmodule
