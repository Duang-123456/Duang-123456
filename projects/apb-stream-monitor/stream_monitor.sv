// APB3 register slave and passive valid/ready stream monitor. Single clock.
module stream_monitor #(parameter WIDTH = 32) (
    input wire clk, input wire reset_n,
    input wire psel, input wire penable, input wire pwrite,
    input wire [7:0] paddr, input wire [31:0] pwdata,
    output reg [31:0] prdata, output wire pready, output wire pslverr,
    input wire stream_valid, input wire stream_ready, output wire irq
);
    localparam CTRL=8'h00, THRESH=8'h04, CMD=8'h08, STATUS=8'h0c;
    localparam CYC=8'h10, XFER=8'h14, STALL=8'h18, EMPTY=8'h1c, LONGEST=8'h20;
    reg enable, irq_enable, alarm;
    reg [WIDTH-1:0] threshold, cycles, transfers, stalled, empty, current_run, longest_run;
    reg [WIDTH-1:0] snap_cycles, snap_transfers, snap_stalled, snap_empty, snap_longest;
    wire access = psel && penable;
    reg illegal;
    wire write_ok = access && pwrite && !illegal;
    wire clear = write_ok && paddr == CMD && pwdata[1];
    wire snapshot = write_ok && paddr == CMD && pwdata[0];
    assign irq = irq_enable && alarm;
    assign pready = 1'b1;
    assign pslverr = access && illegal;

    function automatic [WIDTH-1:0] increment(input [WIDTH-1:0] value);
        increment = (&value) ? value : value + 1'b1;
    endfunction
    wire [WIDTH-1:0] next_run = increment(current_run);

    always @* begin
        illegal = 1'b0;
        prdata = 32'b0;
        case (paddr)
            CTRL:   begin prdata = {30'b0,irq_enable,enable}; illegal = pwrite && |pwdata[31:2]; end
            THRESH: prdata = threshold;
            CMD:    illegal = pwrite && (|pwdata[31:2] || pwdata[1:0] == 2'b11);
            STATUS: begin prdata = alarm; illegal = pwrite && |pwdata[31:1]; end
            CYC:    begin prdata = snap_cycles; illegal = pwrite; end
            XFER:   begin prdata = snap_transfers; illegal = pwrite; end
            STALL:  begin prdata = snap_stalled; illegal = pwrite; end
            EMPTY:  begin prdata = snap_empty; illegal = pwrite; end
            LONGEST:begin prdata = snap_longest; illegal = pwrite; end
            default: illegal = 1'b1;
        endcase
    end

    always @(posedge clk) begin
        if (!reset_n) begin
            enable <= 0; irq_enable <= 0; threshold <= 0;
        end else if (write_ok) begin
            if (paddr == CTRL) begin
                enable <= pwdata[0]; irq_enable <= pwdata[1];
            end
            if (paddr == THRESH) threshold <= pwdata[WIDTH-1:0];
        end
        if (!reset_n || clear) begin
            cycles <= 0; transfers <= 0; stalled <= 0; empty <= 0;
            current_run <= 0; longest_run <= 0; alarm <= 0;
        end else begin
            if (write_ok && paddr == STATUS && pwdata[0]) alarm <= 0;
            if (enable) begin
                cycles <= increment(cycles);
                if (!stream_valid) empty <= increment(empty);
                else if (stream_ready) transfers <= increment(transfers);
                else stalled <= increment(stalled);
            end
            if (enable && stream_valid && !stream_ready) begin
                current_run <= next_run;
                if (next_run > longest_run) longest_run <= next_run;
                // A concurrent threshold event takes precedence over software ack.
                if (threshold != 0 && next_run >= threshold) alarm <= 1;
            end else current_run <= 0;
        end
        if (!reset_n || clear) begin
            snap_cycles <= 0; snap_transfers <= 0; snap_stalled <= 0;
            snap_empty <= 0; snap_longest <= 0;
        end else if (snapshot) begin
            // Sample the complete live bank just before this clock edge.
            snap_cycles <= cycles; snap_transfers <= transfers; snap_stalled <= stalled;
            snap_empty <= empty; snap_longest <= longest_run;
        end
    end
endmodule
