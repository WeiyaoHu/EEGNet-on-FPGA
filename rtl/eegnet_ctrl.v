// eegnet_ctrl.v
// On-board controller:
//   1. Parse UART frame: AA | id(2) | label(1) | 16500 bytes INT8 | XOR
//      Write byte-by-byte into the input BRAM (in_we/in_addr/in_data)
//   2. Once full, start the IP (ip_start), wait for ip_done
//   3. argmax over the 4 captured logits -> pred
//   4. Update the 4x4 confusion matrix cm[true][pred]
//   5. Reply 55 | id(2) | pred(1)
//   6. Drive the 7-seg displays: RUN mode shows trial id / prediction / true label;
//      REVIEW mode (toggled by BTNC) uses BTNL/R to pick a class, BTNU/D to pick a
//      metric, displaying Acc/Prec/Rec/F1
// logits_flat: 4 x 32-bit, ap_fixed<18,8> sign-extended to 32 bits.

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
    // ---------------- Frame receive / main FSM ----------------
    localparam S_HDR=0, S_ID0=1, S_ID1=2, S_LABEL=3, S_DATA=4, S_CSUM=5,
               S_RUN=6, S_WAIT=7, S_REPLY0=8, S_REPLY1=9, S_REPLY2=10, S_REPLY3=11, S_DONE=12,
               S_ARGMAX=13, S_CM=14;
    reg [3:0]  st = S_HDR;
    reg [15:0] trial_id = 0;
    reg [1:0]  cur_label = 0;
    reg [14:0] dcnt = 0;
    reg [7:0]  csum = 0;
    reg [1:0]  pred = 0;
    reg [2:0]  rep_i = 0;
    // Display latch: trial id / prediction / true label update together in S_CM,
    // so the prediction never lags the other two.
    reg [15:0] disp_id = 0;
    reg [1:0]  disp_pred = 0, disp_true = 0;

    // Confusion matrix cm[true][pred], 10bit
    reg [9:0] cm [0:15];
    integer k;
    initial for (k=0;k<16;k=k+1) cm[k]=0;

    // argmax (signed); logits are ap_fixed<18,8> sign-extended, so 18 bits are enough
    // (shorter carry chain)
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

    always @(posedge clk) begin
        if (rst) begin
            st<=S_HDR; tx_dv<=0; in_we<=0; ip_start<=0; dcnt<=0; rep_i<=0;
            for (k=0;k<16;k=k+1) cm[k]<=0;
        end else begin
            tx_dv<=0; in_we<=0; ip_start<=0;
            case (st)
                S_HDR:   if (rx_dv && rx_byte==8'hAA) begin csum<=0; st<=S_ID0; end
                S_ID0:   if (rx_dv) begin trial_id[15:8]<=rx_byte; csum<=csum^rx_byte; st<=S_ID1; end
                S_ID1:   if (rx_dv) begin trial_id[7:0]<=rx_byte;  csum<=csum^rx_byte; st<=S_LABEL; end
                S_LABEL: if (rx_dv) begin cur_label<=rx_byte[1:0]; csum<=csum^rx_byte; dcnt<=0; st<=S_DATA; end
                S_DATA:  if (rx_dv) begin
                            in_we<=1; in_addr<=dcnt; in_data<=rx_byte;
                            csum<=csum^rx_byte;
                            if (dcnt==15'd16499) st<=S_CSUM;
                            else dcnt<=dcnt+1;
                         end
                S_CSUM:  if (rx_dv) begin
                            // Checksum is not verified; start the IP
                            st<=S_RUN;
                         end
                S_RUN:   begin ip_start<=1; st<=S_WAIT; end
                S_WAIT:   if (ip_done) st<=S_ARGMAX;
                S_ARGMAX: begin pred<=am; st<=S_CM; end                        // registered argmax (timing)
                S_CM:     begin cm[{cur_label, pred}] <= cm[{cur_label, pred}] + 1'b1;  // cm[true*4+pred]++
                            disp_id<=trial_id; disp_pred<=pred; disp_true<=cur_label;
                            rep_i<=0; st<=S_REPLY0; end
                // Reply 55 | id_hi | id_lo | pred (no XOR)
                S_REPLY0: if (!tx_busy) begin tx_dv<=1; tx_byte<=8'h55;            st<=S_REPLY1; end
                S_REPLY1: if (!tx_busy && !tx_dv) begin tx_dv<=1; tx_byte<=trial_id[15:8]; st<=S_REPLY2; end
                S_REPLY2: if (!tx_busy && !tx_dv) begin tx_dv<=1; tx_byte<=trial_id[7:0];  st<=S_REPLY3; end
                S_REPLY3: if (!tx_busy && !tx_dv) begin tx_dv<=1; tx_byte<={6'b0,pred};     st<=S_DONE; end
                S_DONE:  st<=S_HDR;
                default: st<=S_HDR;
            endcase
        end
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
    wire [11:0] tr  = cmv(0,0)+cmv(1,1)+cmv(2,2)+cmv(3,3);                          // correct predictions
    wire [13:0] tot = cmv(0,0)+cmv(0,1)+cmv(0,2)+cmv(0,3)+cmv(1,0)+cmv(1,1)+cmv(1,2)+cmv(1,3)
                     +cmv(2,0)+cmv(2,1)+cmv(2,2)+cmv(2,3)+cmv(3,0)+cmv(3,1)+cmv(3,2)+cmv(3,3);

    // Register the confusion-matrix sums: breaks cm -> 16-term sum -> divider
    reg [11:0] row_r, col_r, tr_r; reg [9:0] tp_r; reg [13:0] tot_r;
    always @(posedge clk) begin
        row_r <= row; col_r <= col; tr_r <= tr; tp_r <= tp; tot_r <= tot;
    end

    // Numerator / denominator of the selected metric (permille = num*1000/den)
    reg [19:0] num; reg [13:0] den;
    always @(*) begin
        case (sel_met)
            2'd0: begin num = tr_r * 1000; den = (tot_r==0)?14'd1:tot_r; end        // Accuracy
            2'd1: begin num = tp_r * 1000; den = (col_r==0)?14'd1:col_r; end        // Precision
            2'd2: begin num = tp_r * 1000; den = (row_r==0)?14'd1:row_r; end        // Recall
            default: begin num = (tp_r*2) * 1000; den = ((row_r+col_r)==0)?14'd1:(row_r+col_r); end // F1
        endcase
    end
    // Register num/den again: breaks sum -> mux -> *1000 -> divider
    reg [19:0] num_q; reg [13:0] den_q;
    always @(posedge clk) begin num_q <= num; den_q <= den; end

    // ---- Sequential divider: permille = num/den (0..1000) ----
    wire [19:0] permille_w;
    div_seq #(.NW(20), .DW(14)) u_div (
        .clk(clk), .rst(rst), .num(num_q), .den(den_q), .quot(permille_w));
    wire [10:0] permille = permille_w[10:0];

    // ---- double-dabble binary-to-BCD (replaces divide-by-10) ----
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

    wire [15:0] pb = bcd4(permille);                  // metric BCD {thousands, hundreds, tens, ones}
    wire [15:0] ib = bcd4({1'b0, disp_id[9:0]});      // trial id BCD (latched)
    wire pm_l0 = (pb[15:12]==0);                       // thousands leading zero
    wire pm_l1 = pm_l0 & (pb[11:8]==0);                // hundreds also leading zero

    // Display assembly
    always @(posedge clk) begin
        if (review) begin
            // Metric "XX.X%": pos3..pos0 = permille digits, decimal point on pos1
            digits <= {16'h0, pb};
            dp_n   <= 8'b1111_1101;                    // light the decimal point on position 1
            blank  <= {4'b1111, pm_l0, pm_l1, 2'b00};  // blank leading zeros
            leds   <= {8'h0, (4'b0001 << sel_met), (4'b0001 << sel_cls)};
        end else begin
            // RUN: pos7..5 = trial id, pos1 = prediction, pos0 = true label (latched)
            digits <= {ib[11:8], ib[7:4], ib[3:0], 8'h0, 4'h0, {2'b0,disp_pred}, {2'b0,disp_true}};
            dp_n   <= 8'hFF;
            blank  <= 8'b0001_1100;
            leds   <= {12'h0, (4'b0001 << disp_pred)};
        end
    end
endmodule
