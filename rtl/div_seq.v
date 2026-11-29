// div_seq.v
// Free-running sequential unsigned divider (restoring, NW cycles per result).
// Recomputes num/den continuously and latches the result into quot.
// Used for the percentage display, replacing a combinational divider on the critical path.

module div_seq #(
    parameter NW = 20,   // dividend width
    parameter DW = 14    // divisor width
)(
    input              clk,
    input              rst,
    input  [NW-1:0]    num,
    input  [DW-1:0]    den,
    output reg [NW-1:0] quot
);
    reg [NW-1:0] N;          // dividend shift register
    reg [NW-1:0] Q;          // quotient accumulator
    reg [DW:0]   R;          // partial remainder (DW+1 bits)
    reg [5:0]    i;
    reg          busy;
    reg [DW-1:0] den_l;

    wire [DW:0] R_shift = {R[DW-1:0], N[NW-1]};

    always @(posedge clk) begin
        if (rst) begin
            busy <= 0; i <= 0; quot <= 0;
        end else if (!busy) begin
            // Load and start
            N <= num; Q <= 0; R <= 0; den_l <= (den==0)?1:den;
            i <= 0; busy <= 1;
        end else begin
            if (R_shift >= {1'b0, den_l}) begin
                R <= R_shift - {1'b0, den_l};
                Q <= {Q[NW-2:0], 1'b1};
            end else begin
                R <= R_shift;
                Q <= {Q[NW-2:0], 1'b0};
            end
            N <= {N[NW-2:0], 1'b0};
            i <= i + 1;
            if (i == NW-1) begin
                quot <= (R_shift >= {1'b0, den_l}) ?
                        {Q[NW-2:0], 1'b1} : {Q[NW-2:0], 1'b0};
                busy <= 0;     // auto-restart
            end
        end
    end
endmodule
