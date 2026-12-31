// ============================================================
// EEGNet on-board controller
//   1. Parse UART frame: AA | id(2) | label(1) | 16500 bytes INT8 | XOR
//      Write byte-by-byte into the input BRAM (in_we/in_addr/in_data)
//   2. Once full, start the IP (ip_start), wait for ip_done
//   3. argmax over the 4 captured logits -> pred
//   4. Update the 4x4 confusion matrix cm[true][pred]
//   5. Reply 55 | id(2) | pred(1), FF on bad XOR/label
//   6. Drive the 7-seg displays: RUN mode shows trial id / prediction / true label;
//      REVIEW mode (toggled by BTNC) uses BTNL/R to pick a class, BTNU/D to pick a
//      metric, displaying Acc/Prec/Rec/F1
//
//   logits arrive as a 4x32bit bus (top captures the logits written by the IP,
//   ap_fixed<18,8> sign-extended to 32)
// ============================================================
module eegnet_ctrl (
    input         clk,
    input         rst,
    // UART
    input         rx_dv,
    input  [7:0]  rx_byte,
    output reg    tx_dv,
    output reg [7:0] tx_byte,
    input         tx_busy,
    // Input BRAM write port
    output reg    wr_bank, rd_bank, fault,
    output reg    in_we,
    output reg [14:0] in_addr,
    output reg [7:0]  in_data,
    // IP handshake
    output reg    ip_start,
    input         ip_done,
    input         ip_idle,
    input  [127:0] logits_flat,   // {logit3,logit2,logit1,logit0}, each 32bit signed
    // Buttons (single-cycle rising edge)
    input         btn_c, btn_l, btn_r, btn_u, btn_d,
    // Display
    output reg [31:0] digits,
    output reg [7:0]  dp_n,
    output reg [7:0]  blank,
    output reg [15:0] leds
);
    // Producer and consumer each own one toggle per bank. Unequal = occupied.
    localparam HDR=0, ID_HI=1, ID_LO=2, LABEL=3, DATA=4, CHECK=5;
    localparam IDLE=0, RUNNING=1, ARGMAX=2, COMMIT=3, REPLY=4;
    reg [2:0] rx_state, state;
    reg [1:0] filled, consumed;
    wire [1:0] full = filled ^ consumed;
    reg [15:0] ids [0:1];
    reg [7:0] labels [0:1];
    reg [1:0] bad;
    reg [14:0] dcnt;
    reg [7:0] csum;
    reg [1:0] pred, rep_i;
    wire [15:0] trial_id = ids[rd_bank];
    wire [1:0] cur_label = labels[rd_bank][1:0];
    // Display latch: trial id / prediction / true label all refresh together when a
    // trial finishes (COMMIT), to avoid the prediction lagging a cycle during reception
    reg [15:0] disp_id = 0;
    reg [1:0]  disp_pred = 0, disp_true = 0;

    // Confusion matrix cm[true][pred], 10bit
    reg [9:0] cm [0:15];
    integer k;
    initial for (k=0;k<16;k=k+1) cm[k]=0;

    // argmax (signed compare); logits are ap_fixed<18,8> sign-extended to 32 bits,
    // comparing the low 18 bits is enough (shortens the carry chain)
    wire signed [17:0] l0 = logits_flat[17:0];
    wire signed [17:0] l1 = logits_flat[49:32];
    wire signed [17:0] l2 = logits_flat[81:64];
    wire signed [17:0] l3 = logits_flat[113:96];
    reg [1:0] am;
    always @(*) begin
        am = 2'd0;
        if (l1 > l0) am = 2'd1;
        if (l2 > ((am==0)?l0:(am==1)?l1:l2)) am = 2'd2;
        if (l3 > ((am==0)?l0:(am==1)?l1:(am==2)?l2:l3)) am = 2'd3;
    end

    // At most two outstanding trials. On overrun stop accepting bytes until reset.
    reg overrun;
    always @(posedge clk) begin
        in_we <= 0;
        if (rst) begin
            rx_state <= HDR; wr_bank <= 0; filled <= 0;
            overrun <= 0; fault <= 0; bad <= 0; dcnt <= 0; csum <= 0;
        end else if (rx_dv && !overrun) begin
            case (rx_state)
              HDR: if (rx_byte == 8'hAA) begin
                  if (full[wr_bank]) begin overrun <= 1; fault <= 1; end
                  else rx_state <= ID_HI;
              end
              ID_HI: begin
                  ids[wr_bank][15:8] <= rx_byte; csum <= rx_byte; rx_state <= ID_LO;
              end
              ID_LO: begin
                  ids[wr_bank][7:0] <= rx_byte; csum <= csum ^ rx_byte; rx_state <= LABEL;
              end
              LABEL: begin
                  labels[wr_bank] <= rx_byte; csum <= csum ^ rx_byte;
                  dcnt <= 0; rx_state <= DATA;
              end
              DATA: begin
                  in_we <= 1; in_addr <= dcnt; in_data <= rx_byte;
                  csum <= csum ^ rx_byte;
                  if (dcnt == 16499) rx_state <= CHECK;
                  else dcnt <= dcnt + 1'b1;
              end
              CHECK: begin
                  bad[wr_bank] <= (csum != rx_byte || labels[wr_bank] > 3);
                  if (csum != rx_byte || labels[wr_bank] > 3) fault <= 1;
                  filled[wr_bank] <= ~filled[wr_bank];
                  wr_bank <= ~wr_bank; rx_state <= HDR;
              end
              default: rx_state <= HDR;
            endcase
        end
    end

    // Keep metadata and bank selection stable until all reply bytes are queued.
    always @(posedge clk) begin
        ip_start <= 0; tx_dv <= 0;
        if (rst) begin
            state <= IDLE; rd_bank <= 0; consumed <= 0; rep_i <= 0;
            disp_id <= 0; disp_pred <= 0; disp_true <= 0;
            for (k=0;k<16;k=k+1) cm[k]<=0;
        end else case (state)
          IDLE: if (full[rd_bank] && ip_idle) begin
              if (bad[rd_bank]) state <= REPLY;
              else begin ip_start <= 1; state <= RUNNING; end
          end
          RUNNING: if (ip_done) state <= ARGMAX;
          ARGMAX: begin pred <= am; state <= COMMIT; end
          COMMIT: begin
              cm[{cur_label,pred}] <= cm[{cur_label,pred}] + 1'b1;
              disp_id <= trial_id; disp_pred <= pred; disp_true <= cur_label;
              state <= REPLY;
          end
          REPLY: if (!tx_busy && !tx_dv) begin
              tx_dv <= 1;
              rep_i <= rep_i + 1'b1;
              case(rep_i)
                0: tx_byte <= 8'h55;
                1: tx_byte <= trial_id[15:8];
                2: tx_byte <= trial_id[7:0];
                3: begin
                    tx_byte <= bad[rd_bank] ? 8'hFF : {6'b0,pred};
                    consumed[rd_bank] <= filled[rd_bank];
                    rd_bank <= ~rd_bank; state <= IDLE;
                end
              endcase
          end
          default: state <= IDLE;
        endcase
    end

    // ---------------- Display mode / buttons ----------------
    reg        review = 0;       // 0=RUN, 1=REVIEW
    reg [1:0]  sel_cls = 0;      // 0..3 class
    reg [1:0]  sel_met = 0;      // 0=Acc 1=Prec 2=Rec 3=F1
    always @(posedge clk) begin
        if (rst) begin review<=0; sel_cls<=0; sel_met<=0; end
        else begin
            if (btn_c) review <= ~review;
            if (btn_l) sel_cls <= sel_cls - 1'b1;
            if (btn_r) sel_cls <= sel_cls + 1'b1;
            if (btn_u) sel_met <= sel_met + 1'b1;
            if (btn_d) sel_met <= sel_met - 1'b1;
        end
    end

    // Confusion-matrix derived quantities
    function [9:0] cmv(input [1:0] t, input [1:0] p); cmv = cm[{t,p}]; endfunction
    wire [11:0] row = cmv(sel_cls,0)+cmv(sel_cls,1)+cmv(sel_cls,2)+cmv(sel_cls,3); // true label is this class
    wire [11:0] col = cmv(0,sel_cls)+cmv(1,sel_cls)+cmv(2,sel_cls)+cmv(3,sel_cls); // predicted as this class
    wire [9:0]  tp  = cmv(sel_cls,sel_cls);
    wire [11:0] tr  = cmv(0,0)+cmv(1,1)+cmv(2,2)+cmv(3,3);                          // trace
    wire [13:0] tot = cmv(0,0)+cmv(0,1)+cmv(0,2)+cmv(0,3)+cmv(1,0)+cmv(1,1)+cmv(1,2)+cmv(1,3)
                     +cmv(2,0)+cmv(2,1)+cmv(2,2)+cmv(2,3)+cmv(3,0)+cmv(3,1)+cmv(3,2)+cmv(3,3);

    // Register the confusion-matrix sums for one cycle, breaking the long
    // combinational path cm -> 16-term sum -> divider
    reg [11:0] row_r, col_r, tr_r; reg [9:0] tp_r; reg [13:0] tot_r;
    always @(posedge clk) begin
        row_r <= row; col_r <= col; tr_r <= tr; tp_r <= tp; tot_r <= tot;
    end

    // Numerator/denominator of the selected metric (permille = num*1000/den), using the registered sums
    reg [19:0] num; reg [13:0] den;
    always @(*) begin
        case (sel_met)
            2'd0: begin num = tr_r * 1000; den = (tot_r==0)?14'd1:tot_r; end        // Accuracy
            2'd1: begin num = tp_r * 1000; den = (col_r==0)?14'd1:col_r; end        // Precision
            2'd2: begin num = tp_r * 1000; den = (row_r==0)?14'd1:row_r; end        // Recall
            default: begin num = (tp_r*2) * 1000; den = ((row_r+col_r)==0)?14'd1:(row_r+col_r); end // F1
        endcase
    end
    // Register num/den one more cycle to fully break the residual path
    // sum->mux->*1000->divider (closes the last 0.13ns)
    reg [19:0] num_q; reg [13:0] den_q;
    always @(posedge clk) begin num_q <= num; den_q <= den; end

    // ---- Sequential divider computes permille = num/den (0..1000), avoiding the huge delay of combinational division ----
    wire [19:0] permille_w;
    div_seq #(.NW(20), .DW(14)) u_div (
        .clk(clk), .rst(rst), .num(num_q), .den(den_q), .quot(permille_w));
    wire [10:0] permille = permille_w[10:0];

    // ---- double-dabble binary-to-BCD (fast combinational, replaces the slow divide-by-10) ----
    function [15:0] bcd4(input [10:0] bin);
        integer j; reg [26:0] s;
        begin
            s = 27'd0; s[10:0] = bin;
            for (j=0;j<11;j=j+1) begin
                if (s[14:11] >= 5) s[14:11] = s[14:11] + 3;
                if (s[18:15] >= 5) s[18:15] = s[18:15] + 3;
                if (s[22:19] >= 5) s[22:19] = s[22:19] + 3;
                if (s[26:23] >= 5) s[26:23] = s[26:23] + 3;
                s = s << 1;
            end
            bcd4 = s[26:11];
        end
    endfunction

    wire [15:0] pb = bcd4(permille);                  // metric value BCD {thousands,hundreds,tens,ones}
    wire [15:0] ib = bcd4({1'b0, disp_id[9:0]});      // trial id BCD (using latched value)
    wire pm_l0 = (pb[15:12]==0);                       // thousands leading zero
    wire pm_l1 = pm_l0 & (pb[11:8]==0);                // hundreds also leading zero

    // Display assembly
    always @(posedge clk) begin
        if (review) begin
            // Metric "XX.X%": pos3=thousands pos2=hundreds pos1=tens(dp) pos0=ones (permille/10 . permille%10)
            digits <= {16'h0, pb};
            dp_n   <= 8'b1111_1101;                    // light the decimal point on position 1
            blank  <= {4'b1111, pm_l0, pm_l1, 2'b00};  // blank leading zeros, show positions 1..0 + valid high digits
            leds   <= {8'h0, (4'b0001 << sel_met), (4'b0001 << sel_cls)};
        end else begin
            // RUN: pos7..5 = trial id, pos1 = prediction, pos0 = true label (all latched values, switch together)
            digits <= {ib[11:8], ib[7:4], ib[3:0], 8'h0, 4'h0, {2'b0,disp_pred}, {2'b0,disp_true}};
            dp_n   <= 8'hFF;
            blank  <= 8'b0001_1100;
            leds   <= {12'h0, (4'b0001 << disp_pred)};
        end
    end
endmodule
