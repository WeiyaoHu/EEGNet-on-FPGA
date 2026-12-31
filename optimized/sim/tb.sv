`timescale 1ns/1ps
// System test with the same behavioral EEGNet IP as the original design.
// Drive the external UART pin at 6 Mbaud without waiting for replies.
module tb;
    reg clk = 0, rst = 1, rx = 1;
    always #5 clk = ~clk;
    wire tx;
    wire [15:0] leds;
    top_eegnet dut (
        .CLK100MHZ(clk), .CPU_RESETN(!rst), .SW(16'h0003),
        .UART_TXD_IN(rx), .UART_RXD_OUT(tx), .LED(leds),
        .BTNC(1'b0), .BTNL(1'b0), .BTNR(1'b0), .BTNU(1'b0), .BTND(1'b0)
    );

    // The stub predicts sum(input) mod 4. For trial n, that is (n+1) mod 4.
    function automatic [7:0] sample(input integer n, input integer addr);
        sample = (addr == 16499) ? (2*n+1) : n;
    endfunction

    task automatic send_byte(input [7:0] data);
        reg [9:0] bits;
        integer i;
        begin
            bits = {1'b1, data, 1'b0};
            for (i = 0; i < 10; i = i+1) begin
                rx = bits[i];
                #(1000.0/6);
            end
        end
    endtask

    task automatic frame(input [7:0] n, input corrupt);
        integer i;
        reg [7:0] checksum;
        begin
            send_byte(8'hAA);
            send_byte(1);  // Trial ID high byte
            send_byte(n);
            send_byte(n);  // Label
            checksum = 1 ^ n ^ n;
            for (i = 0; i < 16500; i = i+1) begin
                send_byte(sample(n, i));
                checksum = checksum ^ sample(n, i);
            end
            send_byte(checksum ^ corrupt);
        end
    endtask

    wire reply_valid;
    wire [7:0] reply_byte;
    uart_rx receiver(clk, rst, tx, 4'd6, reply_valid, reply_byte);
    reg [31:0] expected [0:3];
    integer nbytes = 0, writes = 0, overlap = 0, starts = 0, reads = 0;
    reg read_pending = 0;
    reg [7:0] expected_data;
    always @(posedge clk) begin
        if (dut.ip_start) begin
            if (!dut.ip_idle) $fatal(1, "IP already busy");
            starts <= starts + 1;
        end
        if (dut.in_we) begin
            if (dut.in_addr !== writes % 16500 || dut.wr_bank !== (writes/16500)%2)
                $fatal(1, "Unexpected address or bank at byte %d", writes);
            if (!dut.ip_idle && dut.wr_bank == dut.rd_bank) $fatal(1, "Overwrite");
            if (!dut.ip_idle) overlap <= overlap + 1;
            writes <= writes + 1;
        end
        // The input BRAM returns data one clock after each read request.
        if (read_pending) begin
            if (dut.ip_in_q !== expected_data) $fatal(1, "Read mismatch at %d", reads);
            reads <= reads + 1;
        end
        read_pending <= dut.ip_in_ce;
        if (dut.ip_in_ce)
            expected_data <= sample(dut.u_ctrl.trial_id[7:0], dut.ip_in_addr);
        if (reply_valid) begin
            if (nbytes >= 16 || reply_byte !== expected[nbytes/4][(3-nbytes%4)*8+:8])
                $fatal(1, "Unexpected reply byte %d = %x", nbytes, reply_byte);
            nbytes <= nbytes + 1;
        end
    end

    // Independent TX/RX loopback for every byte value at all four settings.
    reg [3:0] rate;
    reg issue = 0;
    reg [7:0] payload;
    wire busy, line, valid;
    wire [7:0] received;
    uart_tx sender(clk, rst, issue, payload, rate, line, busy, );
    uart_rx loopback(clk, rst, line, rate, valid, received);
    integer count = 0;
    always @(posedge clk) if (valid) begin
        if (received !== count[7:0]) $fatal(1, "Loopback mismatch at %d Mbaud", rate);
        count <= count + 1;
    end

    task automatic loop_test(input [3:0] speed);
        integer i;
        begin
            rate = speed;
            count = 0;
            #200;
            for (i = 0; i < 256; i = i+1) begin
                @(negedge clk);
                payload = i;
                issue = 1;
                @(negedge clk);
                issue = 0;
                wait (!busy);
            end
            #200;
            if (count != 256) $fatal(1, "Missing loopback bytes");
        end
    endtask

    initial begin
        expected[0] = 32'h55010001;
        expected[1] = 32'h55010102;
        expected[2] = 32'h550102FF;
        expected[3] = 32'h55010300;
        #100;
        rst = 0;
        fork
            begin
                frame(0, 0);
                frame(1, 0);
                frame(2, 1);  // Reject this frame, then accept the next one.
                frame(3, 0);
                wait (nbytes == 16);
                if (leds[15] !== 1 || overlap == 0 || starts != 3 || writes != 66000 ||
                    reads != 49500 || dut.u_ctrl.cm[1] !== 1 || dut.u_ctrl.cm[6] !== 1 ||
                    dut.u_ctrl.cm[12] !== 1)
                    $fatal(1, "Controller or statistics mismatch");
            end
            begin
                loop_test(3);
                loop_test(4);
                loop_test(6);
                loop_test(12);
            end
        join
        $display("PASS: 4 baud rates, overlap=%d, ordered replies, XOR rejection and recovery", overlap);
        $finish;
    end
    initial begin
        #150000000;
        $fatal(1, "Timeout");
    end
endmodule
