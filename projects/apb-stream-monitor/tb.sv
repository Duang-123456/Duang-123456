module tb #(parameter WIDTH=32);
    reg clk=0;
    reg reset_n, psel, penable, pwrite, stream_valid, stream_ready;
    reg [7:0] paddr;
    reg [31:0] pwdata;
    wire [31:0] prdata;
    wire pready, pslverr, irq;
    stream_monitor #(.WIDTH(WIDTH)) dut (.*);
    integer fin, fout, count, extra;
    initial begin
        fin=$fopen("stimulus.txt","r");
        fout=$fopen("observations.txt","w");
        if (!fin || !fout) $fatal(1,"Missing trace file");
        while (!$feof(fin)) begin
            count=$fscanf(fin,"%d %d %d %d %h %h %d %d\n",
                reset_n, psel, penable, pwrite, paddr, pwdata, stream_valid, stream_ready);
            if (count==8) begin
                #4;
                $fdisplay(fout,"%0h %0h %0h %0h",prdata,pready,pslverr,irq);
                #1 clk=1;
                #5 clk=0;
            end else if (!$feof(fin)) $fatal(1,"Malformed trace");
        end
        $fclose(fin); $fclose(fout); $finish;
    end
endmodule
