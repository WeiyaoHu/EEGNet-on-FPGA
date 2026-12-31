// 8N1, 100 MHz. Carry the fractional phase across bits, resync on each start.
module uart_rx(input i_clk, i_rst, i_rx, input [3:0] mbaud,
               output reg o_dv, output reg [7:0] o_byte);
    (* ASYNC_REG = "TRUE" *) reg rx1=1, rx2=1;
    reg [6:0] phase;
    reg [3:0] pos=0;
    wire [7:0] next_phase = phase + mbaud;
    always @(posedge i_clk) begin
        rx1 <= i_rx; rx2 <= rx1;
        o_dv <= 0;
        if (i_rst) pos <= 0;
        else if (pos==0) begin
            if (!rx2) begin pos <= 1; phase <= 50; end
        end else if (next_phase < 100) phase <= next_phase;
        else begin
            phase <= next_phase - 100;
            if (pos==1) pos <= rx2 ? 0 : 2;
            else if (pos==10) begin o_dv <= rx2; pos <= 0; end
            else begin
                o_byte <= {rx2,o_byte[7:1]};
                pos <= pos+1'b1;
            end
        end
    end
endmodule
