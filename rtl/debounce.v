// debounce.v
// Button debounce with a one-cycle rising-edge pulse.
// A level is accepted after it is stable for ~10 ms. Nexys A7 buttons are active high.

module debounce #(
    parameter STABLE_CNT = 1000000   // 100MHz * 10ms
)(
    input      i_clk,
    input      i_rst,
    input      i_btn,
    output reg o_level,    // debounced level
    output reg o_rise      // rising-edge pulse (one cycle)
);
    reg        sync0 = 0, sync1 = 0;
    reg [19:0] cnt = 0;
    reg        level_d = 0;

    always @(posedge i_clk) begin
        sync0 <= i_btn; sync1 <= sync0;
    end

    always @(posedge i_clk) begin
        if (i_rst) begin
            cnt <= 0; o_level <= 0; level_d <= 0; o_rise <= 0;
        end else begin
            o_rise <= 0;
            if (sync1 == o_level) begin
                cnt <= 0;
            end else begin
                cnt <= cnt + 1;
                if (cnt >= STABLE_CNT-1) begin
                    o_level <= sync1;
                    cnt <= 0;
                end
            end
            level_d <= o_level;
            if (o_level & ~level_d) o_rise <= 1;   // rising edge
        end
    end
endmodule
