// seg7_display.v
// Nexys A7 8-digit 7-segment driver (common anode, multiplexed).
//   digits: 8 x 4-bit values (0-F), low digit[0] on the far right
//   dp_n   : 8-bit decimal-point mask (0 = light that digit's decimal point)
//   blank  : 8-bit blanking mask      (1 = that digit fully off)
//   AN     : 8-bit digit select (active low)
//   SEG    : {DP,CG,CF,CE,CD,CC,CB,CA} active low

module seg7_display (
    input        clk,
    input        rst,
    input  [31:0] digits,     // 8 x 4bit, digits[3:0]=rightmost digit
    input  [7:0] dp_n,        // decimal point (active low)
    input  [7:0] blank,       // blanking (high = off)
    output reg [7:0] AN,
    output reg [7:0] SEG       // {DP,CG..CA}
);
    // 17-bit counter: full scan at 100 MHz / 2^17 ≈ 763 Hz, digit select = cnt[16:14]
    reg [16:0] cnt = 0;
    always @(posedge clk) cnt <= cnt + 1;
    wire [2:0] sel = cnt[16:14];

    reg [3:0] nib;
    reg       dp_bit, bl_bit;
    always @(*) begin
        case (sel)
            3'd0: begin nib=digits[3:0];   dp_bit=dp_n[0]; bl_bit=blank[0]; end
            3'd1: begin nib=digits[7:4];   dp_bit=dp_n[1]; bl_bit=blank[1]; end
            3'd2: begin nib=digits[11:8];  dp_bit=dp_n[2]; bl_bit=blank[2]; end
            3'd3: begin nib=digits[15:12]; dp_bit=dp_n[3]; bl_bit=blank[3]; end
            3'd4: begin nib=digits[19:16]; dp_bit=dp_n[4]; bl_bit=blank[4]; end
            3'd5: begin nib=digits[23:20]; dp_bit=dp_n[5]; bl_bit=blank[5]; end
            3'd6: begin nib=digits[27:24]; dp_bit=dp_n[6]; bl_bit=blank[6]; end
            3'd7: begin nib=digits[31:28]; dp_bit=dp_n[7]; bl_bit=blank[7]; end
        endcase
    end

    // hex -> 7 segments (active low, {g,f,e,d,c,b,a})
    reg [6:0] segs;
    always @(*) begin
        case (nib)
            4'h0: segs=7'b1000000; 4'h1: segs=7'b1111001;
            4'h2: segs=7'b0100100; 4'h3: segs=7'b0110000;
            4'h4: segs=7'b0011001; 4'h5: segs=7'b0010010;
            4'h6: segs=7'b0000010; 4'h7: segs=7'b1111000;
            4'h8: segs=7'b0000000; 4'h9: segs=7'b0010000;
            4'hA: segs=7'b0001000; 4'hB: segs=7'b0000011;
            4'hC: segs=7'b1000110; 4'hD: segs=7'b0100001;
            4'hE: segs=7'b0000110; 4'hF: segs=7'b0001110;
        endcase
    end

    always @(posedge clk) begin
        if (bl_bit) begin
            AN  <= 8'hFF;          // all off
            SEG <= 8'hFF;
        end else begin
            AN  <= ~(8'b1 << sel); // selected digit active low
            SEG <= {dp_bit, segs};
        end
    end
endmodule
