// uart_tx.v
// UART transmitter, 8N1. Pulse i_dv with i_byte to send;
// o_busy is high while sending, o_done pulses when a byte finishes.

module uart_tx (
    input        i_clk,
    input        i_rst,
    input        i_dv,
    input  [7:0] i_byte,
    input  [15:0] clks_per_bit,  // runtime divisor (baud rate selected by SW)
    output reg   o_tx,
    output reg   o_busy,
    output reg   o_done
);
    localparam S_IDLE = 0, S_START = 1, S_DATA = 2, S_STOP = 3, S_CLEAN = 4;

    reg [2:0]  state = S_IDLE;
    reg [15:0] clk_cnt = 0;
    reg [2:0]  bit_idx = 0;
    reg [7:0]  data = 0;

    always @(posedge i_clk) begin
        if (i_rst) begin
            state <= S_IDLE; o_tx <= 1'b1; o_busy <= 0; o_done <= 0;
        end else begin
            o_done <= 0;
            case (state)
                S_IDLE: begin
                    o_tx <= 1'b1; clk_cnt <= 0; bit_idx <= 0; o_busy <= 0;
                    if (i_dv) begin data <= i_byte; o_busy <= 1; state <= S_START; end
                end
                S_START: begin
                    o_tx <= 1'b0;   // start bit
                    if (clk_cnt < clks_per_bit-1) clk_cnt <= clk_cnt + 1;
                    else begin clk_cnt <= 0; state <= S_DATA; end
                end
                S_DATA: begin
                    o_tx <= data[bit_idx];
                    if (clk_cnt < clks_per_bit-1) clk_cnt <= clk_cnt + 1;
                    else begin
                        clk_cnt <= 0;
                        if (bit_idx < 7) bit_idx <= bit_idx + 1;
                        else begin bit_idx <= 0; state <= S_STOP; end
                    end
                end
                S_STOP: begin
                    o_tx <= 1'b1;   // stop bit
                    if (clk_cnt < clks_per_bit-1) clk_cnt <= clk_cnt + 1;
                    else begin o_done <= 1; o_busy <= 0; clk_cnt <= 0; state <= S_CLEAN; end
                end
                S_CLEAN: state <= S_IDLE;
                default: state <= S_IDLE;
            endcase
        end
    end
endmodule
