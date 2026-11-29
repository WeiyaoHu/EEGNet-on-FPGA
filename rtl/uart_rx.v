// uart_rx.v
// UART receiver, 8N1. clks_per_bit = f_clk / baud (868 at 115200).
// o_dv pulses for one cycle when o_byte is valid.

module uart_rx (
    input        i_clk,
    input        i_rst,
    input        i_rx,        // serial input (already synchronized)
    input  [15:0] clks_per_bit, // runtime divisor (baud rate selected by SW)
    output reg   o_dv,        // data valid, high for one cycle
    output reg [7:0] o_byte
);
    localparam S_IDLE = 0, S_START = 1, S_DATA = 2, S_STOP = 3, S_CLEAN = 4;

    reg [2:0]  state = S_IDLE;
    reg [15:0] clk_cnt = 0;
    reg [2:0]  bit_idx = 0;
    reg        rx_d1 = 1'b1, rx_d2 = 1'b1;

    // Two-flop synchronizer
    always @(posedge i_clk) begin
        rx_d1 <= i_rx;
        rx_d2 <= rx_d1;
    end

    always @(posedge i_clk) begin
        if (i_rst) begin
            state <= S_IDLE; o_dv <= 0; clk_cnt <= 0; bit_idx <= 0;
        end else begin
            o_dv <= 0;
            case (state)
                S_IDLE: begin
                    clk_cnt <= 0; bit_idx <= 0;
                    if (rx_d2 == 1'b0) state <= S_START;   // start-bit falling edge
                end
                S_START: begin
                    if (clk_cnt == (clks_per_bit >> 1)) begin
                        if (rx_d2 == 1'b0) begin clk_cnt <= 0; state <= S_DATA; end
                        else state <= S_IDLE;
                    end else clk_cnt <= clk_cnt + 1;
                end
                S_DATA: begin
                    if (clk_cnt < clks_per_bit-1) clk_cnt <= clk_cnt + 1;
                    else begin
                        clk_cnt <= 0;
                        o_byte[bit_idx] <= rx_d2;
                        if (bit_idx < 7) bit_idx <= bit_idx + 1;
                        else begin bit_idx <= 0; state <= S_STOP; end
                    end
                end
                S_STOP: begin
                    if (clk_cnt < clks_per_bit-1) clk_cnt <= clk_cnt + 1;
                    else begin o_dv <= 1; clk_cnt <= 0; state <= S_CLEAN; end
                end
                S_CLEAN: state <= S_IDLE;
                default: state <= S_IDLE;
            endcase
        end
    end
endmodule
