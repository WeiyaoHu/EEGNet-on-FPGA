// tb_top_eegnet.v
// System testbench for top_eegnet:
//   - read INT8 trials from tb_data, send AA | id_hi | id_lo | label | 16500 B | XOR
//     over UART at 3 Mbaud (SW[1]=1, 33 clk/bit)
//   - receive 55 | id_hi | id_lo | pred and check pred
// Default: with sim/eegnet_0_bhv.v, pred must equal sum(INT8) mod 4.
// With +define+REAL_IP and the real IP, pred must equal the float model's argmax.

`timescale 1ns/1ps
module tb_top_eegnet;

    // ---- Tunable parameters ----
    localparam integer NUM_TRIALS = 2;        // trials to simulate (1-60); ~5.5M cycles each with the stub
    localparam integer CPB        = 33;       // clk/bit, must match the SW baud setting (SW[1]=1 -> 33)
    localparam        INFILE  = "d:/fpga_build/eegnet_hw/tb_data/tb_input_features.dat";
    localparam        LBLFILE = "d:/fpga_build/eegnet_hw/tb_data/tb_labels.dat";
    localparam        PREDFILE= "d:/fpga_build/eegnet_hw/tb_data/tb_output_predictions.dat";

    // ---- DUT ports ----
    reg         CLK100MHZ = 0;
    reg         CPU_RESETN = 0;
    reg         UART_TXD_IN = 1;          // PC->FPGA, idle high
    wire        UART_RXD_OUT;             // FPGA->PC
    reg         BTNC=0, BTNU=0, BTND=0, BTNL=0, BTNR=0;
    reg  [15:0] SW = 16'h0002;            // SW[1]=1 -> cpb=33 (3M)
    wire [7:0]  AN, SEG;
    wire [15:0] LED;

    top_eegnet dut (
        .CLK100MHZ(CLK100MHZ), .CPU_RESETN(CPU_RESETN),
        .UART_TXD_IN(UART_TXD_IN), .UART_RXD_OUT(UART_RXD_OUT),
        .BTNC(BTNC), .BTNU(BTNU), .BTND(BTND), .BTNL(BTNL), .BTNR(BTNR),
        .SW(SW), .AN(AN), .SEG(SEG), .LED(LED));

    // ---- 100MHz clock ----
    always #5 CLK100MHZ = ~CLK100MHZ;

    // ---- Data buffers ----
    reg  [7:0]  data  [0:16499];          // current trial's 16500 bytes
    integer     labels [0:59];
    integer     fin, flbl, fpred, rc, val, t, i;
    integer     exp_stub;                 // stub expectation: sum mod 4
    integer     true_lbl, real_pred;
    real        p0, p1, p2, p3, pmax;
    reg  [7:0]  id_hi, id_lo, csum;
    reg  [7:0]  rx0, rx1, rx2, rx3;
    integer     pass_cnt = 0;

    // ---- UART send: LSB first, 1 start + 8 data + 1 stop ----
    task uart_send_byte(input [7:0] b);
        integer k;
        begin
            UART_TXD_IN = 1'b0;                       // start
            repeat (CPB) @(posedge CLK100MHZ);
            for (k = 0; k < 8; k = k + 1) begin
                UART_TXD_IN = b[k];                   // data, LSB first
                repeat (CPB) @(posedge CLK100MHZ);
            end
            UART_TXD_IN = 1'b1;                        // stop
            repeat (CPB) @(posedge CLK100MHZ);
        end
    endtask

    // ---- UART receive on UART_RXD_OUT ----
    task uart_recv_byte(output [7:0] b);
        integer k;
        begin
            @(negedge UART_RXD_OUT);                  // wait for start-bit falling edge
            repeat (CPB + CPB/2) @(posedge CLK100MHZ);// sample at the middle of bit 0
            for (k = 0; k < 8; k = k + 1) begin
                b[k] = UART_RXD_OUT;
                repeat (CPB) @(posedge CLK100MHZ);
            end
        end
    endtask

    // ---- Main ----
    initial begin
        // ---- Open data files ----
        fin  = $fopen(INFILE,  "r");
        flbl = $fopen(LBLFILE, "r");
        fpred= $fopen(PREDFILE,"r");
        if (fin == 0)  begin $display("ERROR: cannot open %s", INFILE);  $finish; end
        if (flbl == 0) begin $display("ERROR: cannot open %s", LBLFILE); $finish; end

        // ---- Reset ----
        CPU_RESETN = 1'b0;
        repeat (50) @(posedge CLK100MHZ);
        CPU_RESETN = 1'b1;
        repeat (20) @(posedge CLK100MHZ);

        $display("============================================================");
        $display(" EEGNet top_eegnet simulation start  (NUM_TRIALS=%0d, cpb=%0d)", NUM_TRIALS, CPB);
        $display(" Note: stub prediction = sum(INT8) mod 4, only verifies the chain, not real network output");
        $display("============================================================");

        for (t = 0; t < NUM_TRIALS; t = t + 1) begin
            // ---- Read one trial (16500 INT8) and the stub's expected pred ----
            exp_stub = 0;
            for (i = 0; i < 16500; i = i + 1) begin
                rc = $fscanf(fin, "%d", val);
                data[i] = val[7:0];
                exp_stub = exp_stub + val;            // signed sum
            end
            exp_stub = exp_stub & 32'h3;              // mod 4

            // ---- Read the true label ----
            rc = $fscanf(flbl, "%d", true_lbl);

            // ---- Float model argmax from tb_output_predictions.dat ----
            real_pred = -1;
            if (fpred != 0) begin
                rc = $fscanf(fpred, "%f %f %f %f", p0, p1, p2, p3);
                if (rc == 4) begin
                    real_pred = 0; pmax = p0;
                    if (p1 > pmax) begin pmax = p1; real_pred = 1; end
                    if (p2 > pmax) begin pmax = p2; real_pred = 2; end
                    if (p3 > pmax) begin pmax = p3; real_pred = 3; end
                end
            end

            // ---- Assemble the frame and send it over UART ----
            id_hi = (t >> 8);
            id_lo = t[7:0];
            uart_send_byte(8'hAA);
            csum = 8'h00;
            uart_send_byte(id_hi); csum = csum ^ id_hi;
            uart_send_byte(id_lo); csum = csum ^ id_lo;
            uart_send_byte(true_lbl[7:0]); csum = csum ^ true_lbl[7:0];
            for (i = 0; i < 16500; i = i + 1) begin
                uart_send_byte(data[i]);
                csum = csum ^ data[i];
            end
            uart_send_byte(csum);                     // not checked by the controller

            // ---- Wait for the 4-byte reply ----
            uart_recv_byte(rx0);  // 0x55
            uart_recv_byte(rx1);  // id_hi
            uart_recv_byte(rx2);  // id_lo
            uart_recv_byte(rx3);  // pred

            // ---- Check ----
            $display("--- trial %0d ---------------------------------------------", t);
            $display("  reply: head=%02h id=%0d pred=%0d", rx0, {rx1,rx2}, rx3[1:0]);
`ifdef REAL_IP
            // Real IP: pred must equal the float model's argmax
            $display("  check: real network pred=%0d  %s",
                     real_pred, (rx3[1:0]==real_pred) ? "PASS" : "**FAIL**");
            $display("  ref:   true label=%0d", true_lbl);
            if (rx0 == 8'h55 && {rx1,rx2} == t && rx3[1:0] == real_pred)
                pass_cnt = pass_cnt + 1;
`else
            // Stub: pred must equal sum(INT8) mod 4
            $display("  self-check: stub expected pred=%0d  %s",
                     exp_stub, (rx3[1:0]==exp_stub[1:0]) ? "PASS" : "**FAIL**");
            $display("  ref: true label=%0d  real network pred=%0d", true_lbl, real_pred);
            if (rx0 == 8'h55 && {rx1,rx2} == t && rx3[1:0] == exp_stub[1:0])
                pass_cnt = pass_cnt + 1;
`endif
        end

        $display("============================================================");
        $display(" Done: %0d / %0d trials passed the chain self-check", pass_cnt, NUM_TRIALS);
        $display("============================================================");
        $fclose(fin); $fclose(flbl);
        if (fpred != 0) $fclose(fpred);
        $finish;
    end

    // ---- Watchdog ----
    initial begin
        #200_000_000;   // 200 ms simulation time
        $display("** TIMEOUT: did not finish within 200ms, forcing stop **");
        $finish;
    end

    // ---- Waveform dump (+define+DUMP) ----
    // Submodules only; the 16500-byte input BRAM would make the VCD very large
`ifdef DUMP
    initial begin
        $dumpfile("tb_top_eegnet.vcd");
        $dumpvars(0, tb_top_eegnet.dut.u_ctrl);
        $dumpvars(0, tb_top_eegnet.dut.u_eegnet);
        $dumpvars(0, tb_top_eegnet.dut.u_rx);
        $dumpvars(0, tb_top_eegnet.dut.u_tx);
        $dumpvars(0, tb_top_eegnet.dut.u_seg);
    end
`endif

endmodule
