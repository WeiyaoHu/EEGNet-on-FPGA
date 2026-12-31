// 8N1 at 100 MHz, same fractional divider as the receiver.
module uart_tx(input i_clk, i_rst, i_dv, input [7:0] i_byte, input [3:0] mbaud,
               output reg o_tx, o_busy, o_done);
    initial o_tx = 1'b1;
    reg [6:0] phase;
    reg [3:0] left;
    reg [8:0] data;
    wire [7:0] next_phase = phase + mbaud;
    always @(posedge i_clk) begin
        o_done <= 0;
        if (i_rst) begin o_tx <= 1; o_busy <= 0; end
        else if (!o_busy) begin
            if (i_dv) begin
                o_busy <= 1; o_tx <= 0; data <= {1'b1,i_byte};
                left <= 10; phase <= 0;
            end
        end else if (next_phase < 100) phase <= next_phase;
        else begin
            phase <= next_phase - 100;
            left <= left - 1'b1;
            data <= {1'b1,data[8:1]};
            o_tx <= data[0];
            if (left==1) begin o_busy <= 0; o_done <= 1; end
        end
    end
endmodule
