// top_eegnet.v
// Top level for Nexys A7-100T:
//   PC --UART--> input BRAM --> EEGNet IP --> argmax --> 7-seg / LED + UART reply

module top_eegnet (
    input         CLK100MHZ,
    input         CPU_RESETN,      // active low
    input         UART_TXD_IN,     // PC->FPGA (FPGA receives)
    output        UART_RXD_OUT,    // FPGA->PC (FPGA transmits)
    input         BTNC, BTNU, BTND, BTNL, BTNR,
    input  [15:0] SW,
    output [7:0]  AN,
    output [7:0]  SEG,             // {DP,CG..CA}
    output [15:0] LED
);
    wire clk = CLK100MHZ;
    wire rst = ~CPU_RESETN;
    // Baud rate: SW1 = 1 -> 3M (33 clk/bit); else SW0 selects 921600 (109) / 115200 (868)
    wire [15:0] cpb = SW[1] ? 16'd33 : (SW[0] ? 16'd109 : 16'd868);

    // ---------------- UART ----------------
    wire       rx_dv;  wire [7:0] rx_byte;
    uart_rx u_rx (
        .i_clk(clk), .i_rst(rst), .i_rx(UART_TXD_IN), .clks_per_bit(cpb),
        .o_dv(rx_dv), .o_byte(rx_byte));

    wire       tx_dv;  wire [7:0] tx_byte;  wire tx_busy;
    uart_tx u_tx (
        .i_clk(clk), .i_rst(rst), .i_dv(tx_dv), .i_byte(tx_byte), .clks_per_bit(cpb),
        .o_tx(UART_RXD_OUT), .o_busy(tx_busy), .o_done());

    // ---------------- Button debounce ----------------
    wire bc,bu,bd,bl,br;
    debounce d_c(.i_clk(clk),.i_rst(rst),.i_btn(BTNC),.o_level(),.o_rise(bc));
    debounce d_u(.i_clk(clk),.i_rst(rst),.i_btn(BTNU),.o_level(),.o_rise(bu));
    debounce d_dn(.i_clk(clk),.i_rst(rst),.i_btn(BTND),.o_level(),.o_rise(bd));
    debounce d_l(.i_clk(clk),.i_rst(rst),.i_btn(BTNL),.o_level(),.o_rise(bl));
    debounce d_r(.i_clk(clk),.i_rst(rst),.i_btn(BTNR),.o_level(),.o_rise(br));

    // ---------------- Controller ----------------
    wire        in_we;  wire [14:0] in_addr;  wire [7:0] in_data;
    wire        ip_start, ip_done, ip_idle;
    wire [127:0] logits_flat;
    wire [31:0] digits;  wire [7:0] dp_n, blank;  wire [15:0] leds;

    eegnet_ctrl u_ctrl (
        .clk(clk), .rst(rst),
        .rx_dv(rx_dv), .rx_byte(rx_byte),
        .tx_dv(tx_dv), .tx_byte(tx_byte), .tx_busy(tx_busy),
        .in_we(in_we), .in_addr(in_addr), .in_data(in_data),
        .ip_start(ip_start), .ip_done(ip_done), .ip_idle(ip_idle),
        .logits_flat(logits_flat),
        .btn_c(bc), .btn_l(bl), .btn_r(br), .btn_u(bu), .btn_d(bd),
        .digits(digits), .dp_n(dp_n), .blank(blank), .leds(leds));

    // ---------------- Input dual-port BRAM (16500 x 8) ----------------
    // Port A: controller writes; Port B: IP reads (registered, 1-cycle latency)
    wire [14:0] ip_in_addr;  wire ip_in_ce;  reg [7:0] ip_in_q;
    (* ram_style="block" *) reg [7:0] mem [0:16499];
    always @(posedge clk) begin
        if (in_we) mem[in_addr] <= in_data;          // Port A write
        if (ip_in_ce) ip_in_q <= mem[ip_in_addr];    // Port B read
    end

    // ---------------- IP instance ----------------
    wire [1:0]  lg_addr;  wire lg_ce, lg_we;  wire [31:0] lg_d;
    eegnet_0 u_eegnet (   // from create_ip (IP catalog flow; includes floating-point cores)
        .ap_clk(clk), .ap_rst(rst), .ap_start(ip_start),
        .ap_done(ip_done), .ap_idle(ip_idle), .ap_ready(),
        .input_r_address0(ip_in_addr), .input_r_ce0(ip_in_ce), .input_r_q0(ip_in_q),
        .logits_address0(lg_addr), .logits_ce0(lg_ce), .logits_we0(lg_we), .logits_d0(lg_d));

    // ---------------- Capture the 4 logits ----------------
    reg [31:0] lg [0:3];
    always @(posedge clk) if (lg_ce & lg_we) lg[lg_addr] <= lg_d;
    assign logits_flat = {lg[3], lg[2], lg[1], lg[0]};

    // ---------------- Display ----------------
    seg7_display u_seg(.clk(clk), .rst(rst), .digits(digits),
        .dp_n(dp_n), .blank(blank), .AN(AN), .SEG(SEG));
    assign LED = leds;

endmodule
