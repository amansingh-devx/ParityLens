       IDENTIFICATION DIVISION.
       PROGRAM-ID. INTCALC.
      *================================================================
      * INTCALC - month-end interest and fee batch (synthetic sample)
      * Written from scratch for the ParityLens prototype. MIT licence.
      * CUSTIN -> one result line per record + trailer -> RPTOUT.
      * Input record (35 bytes):
      *   1-8   customer id            X(8)
      *   9     account type           X      S=savings C=checking L=loan
      *   10-19 balance                S9(7)V99 sign leading separate
      *   20-24 annual rate            9V9999   e.g. 00350 = 3.5%
      *   25-32 open date              9(8)     YYYYMMDD
      *   33-35 days in period         9(3)
      *================================================================
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT CUST-FILE ASSIGN TO "CUSTIN"
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS WS-IN-STATUS.
           SELECT RPT-FILE ASSIGN TO "RPTOUT"
               ORGANIZATION IS LINE SEQUENTIAL
               FILE STATUS IS WS-OUT-STATUS.

       DATA DIVISION.
       FILE SECTION.
       FD  CUST-FILE.
       01  CUST-REC.
           05 CR-CUST-ID          PIC X(8).
           05 CR-ACCT-TYPE        PIC X.
           05 CR-BALANCE          PIC S9(7)V99
                                  SIGN IS LEADING SEPARATE.
           05 CR-RATE             PIC 9V9999.
           05 CR-OPEN-DATE.
              10 CR-OPEN-YYYY     PIC 9(4).
              10 CR-OPEN-MM       PIC 99.
              10 CR-OPEN-DD       PIC 99.
           05 CR-OPEN-DATE-N REDEFINES CR-OPEN-DATE PIC 9(8).
           05 CR-DAYS             PIC 9(3).
       FD  RPT-FILE.
       01  RPT-REC                PIC X(100).

       WORKING-STORAGE SECTION.
       01  WS-IN-STATUS           PIC XX.
       01  WS-OUT-STATUS          PIC XX.
       01  WS-EOF-FLAG            PIC X VALUE "N".
           88 END-OF-FILE         VALUE "Y".
      * Fixed run date keeps the batch deterministic for parity runs.
       01  WS-RUN-DATE            PIC 9(8) VALUE 20261130.
       01  WS-LOYALTY-CUTOFF      PIC 9(8) VALUE 20161130.
       01  WS-REC-STATUS          PIC XX.
       01  WS-REASON              PIC XX.
       01  WS-EFF-RATE            PIC S99V9(4)  COMP-3.
       01  WS-DAILY-RATE          PIC S9V9(8)   COMP-3.
       01  WS-INTEREST            PIC S9(7)V99  COMP-3.
       01  WS-FEE                 PIC S9(5)V99  COMP-3.
       01  WS-NEW-BAL             PIC S9(7)V99  COMP-3.
       01  WS-DIM                 PIC 99.
       01  WS-LEAP                PIC X.
       01  WS-COUNTERS.
           05 WS-CNT-READ         PIC 9(6) VALUE 0.
           05 WS-CNT-OK           PIC 9(6) VALUE 0.
           05 WS-CNT-OV           PIC 9(6) VALUE 0.
           05 WS-CNT-RJ           PIC 9(6) VALUE 0.
       01  WS-TOT-INTEREST        PIC S9(11)V99 COMP-3 VALUE 0.
       01  WS-TOT-FEES            PIC S9(11)V99 COMP-3 VALUE 0.
       01  WS-DETAIL-LINE.
           05 DL-CUST-ID          PIC X(8).
           05 FILLER              PIC X VALUE SPACE.
           05 DL-STATUS           PIC XX.
           05 FILLER              PIC X VALUE SPACE.
           05 DL-REASON           PIC XX.
           05 FILLER              PIC X VALUE SPACE.
           05 DL-INTEREST         PIC -(8)9.99.
           05 FILLER              PIC X VALUE SPACE.
           05 DL-FEE              PIC -(8)9.99.
           05 FILLER              PIC X VALUE SPACE.
           05 DL-NEW-BAL          PIC -(8)9.99.
       01  WS-TRAILER-LINE.
           05 FILLER              PIC X(8) VALUE "TRAILER ".
           05 FILLER              PIC X(5) VALUE "READ=".
           05 TL-READ             PIC 9(6).
           05 FILLER              PIC X(4) VALUE " OK=".
           05 TL-OK               PIC 9(6).
           05 FILLER              PIC X(4) VALUE " OV=".
           05 TL-OV               PIC 9(6).
           05 FILLER              PIC X(4) VALUE " RJ=".
           05 TL-RJ               PIC 9(6).
           05 FILLER              PIC X(5) VALUE " INT=".
           05 TL-INTEREST         PIC -(11)9.99.
           05 FILLER              PIC X(5) VALUE " FEE=".
           05 TL-FEES             PIC -(11)9.99.

       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-OPEN-FILES
           PERFORM 2000-READ-CUST
           PERFORM UNTIL END-OF-FILE
               PERFORM 3000-PROCESS-RECORD
               PERFORM 2000-READ-CUST
           END-PERFORM
           PERFORM 8000-WRITE-TRAILER
           PERFORM 9000-CLOSE-FILES
           STOP RUN.

       1000-OPEN-FILES.
           OPEN INPUT CUST-FILE
           IF WS-IN-STATUS NOT = "00"
               DISPLAY "INTCALC: CANNOT OPEN INPUT, STATUS="
                       WS-IN-STATUS
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF
           OPEN OUTPUT RPT-FILE
           IF WS-OUT-STATUS NOT = "00"
               DISPLAY "INTCALC: CANNOT OPEN OUTPUT, STATUS="
                       WS-OUT-STATUS
               CLOSE CUST-FILE
               MOVE 12 TO RETURN-CODE
               STOP RUN
           END-IF.

       2000-READ-CUST.
           READ CUST-FILE
               AT END
                   SET END-OF-FILE TO TRUE
           END-READ
           IF NOT END-OF-FILE
               IF WS-IN-STATUS = "00" OR "04" OR "06"
                   ADD 1 TO WS-CNT-READ
               ELSE
                   DISPLAY "INTCALC: READ ERROR, STATUS=" WS-IN-STATUS
                   MOVE 16 TO RETURN-CODE
                   SET END-OF-FILE TO TRUE
               END-IF
           END-IF.

       3000-PROCESS-RECORD.
           MOVE "OK" TO WS-REC-STATUS
           MOVE SPACES TO WS-REASON
           MOVE ZERO TO WS-INTEREST WS-FEE WS-NEW-BAL
           PERFORM 3100-VALIDATE-RECORD
           IF WS-REC-STATUS = "OK"
               PERFORM 4000-CALC-INTEREST
           END-IF
           IF WS-REC-STATUS = "OK"
               PERFORM 5000-CALC-FEES
           END-IF
           IF WS-REC-STATUS = "OK"
               PERFORM 6000-UPDATE-BALANCE
           END-IF
           PERFORM 7000-WRITE-DETAIL.

      * Bad-record path: file status 04/06 (record length) and field
      * checks reject the record with a reason code instead of abending.
       3100-VALIDATE-RECORD.
           EVALUATE TRUE
               WHEN WS-IN-STATUS = "04" OR WS-IN-STATUS = "06"
                   MOVE "LN" TO WS-REASON
               WHEN CR-BALANCE NOT NUMERIC
                 OR CR-RATE NOT NUMERIC
                 OR CR-DAYS NOT NUMERIC
                   MOVE "NM" TO WS-REASON
               WHEN CR-ACCT-TYPE NOT = "S" AND NOT = "C" AND NOT = "L"
                   MOVE "AT" TO WS-REASON
               WHEN CR-OPEN-DATE-N NOT NUMERIC
                   MOVE "DT" TO WS-REASON
               WHEN OTHER
                   PERFORM 3200-VALIDATE-DATE
           END-EVALUATE
           IF WS-REASON NOT = SPACES
               MOVE "RJ" TO WS-REC-STATUS
           END-IF.

       3200-VALIDATE-DATE.
           IF CR-OPEN-YYYY < 1900 OR CR-OPEN-MM < 1 OR CR-OPEN-MM > 12
               MOVE "DT" TO WS-REASON
           ELSE
               PERFORM 3300-DAYS-IN-MONTH
               IF CR-OPEN-DD < 1 OR CR-OPEN-DD > WS-DIM
                   MOVE "DT" TO WS-REASON
               ELSE
                   IF CR-OPEN-DATE-N > WS-RUN-DATE
                       MOVE "FD" TO WS-REASON
                   END-IF
               END-IF
           END-IF.

       3300-DAYS-IN-MONTH.
           EVALUATE CR-OPEN-MM
               WHEN 2
                   PERFORM 3400-CHECK-LEAP
                   IF WS-LEAP = "Y"
                       MOVE 29 TO WS-DIM
                   ELSE
                       MOVE 28 TO WS-DIM
                   END-IF
               WHEN 4 WHEN 6 WHEN 9 WHEN 11
                   MOVE 30 TO WS-DIM
               WHEN OTHER
                   MOVE 31 TO WS-DIM
           END-EVALUATE.

       3400-CHECK-LEAP.
           MOVE "N" TO WS-LEAP
           IF FUNCTION MOD(CR-OPEN-YYYY, 4) = 0
               MOVE "Y" TO WS-LEAP
               IF FUNCTION MOD(CR-OPEN-YYYY, 100) = 0
                  AND FUNCTION MOD(CR-OPEN-YYYY, 400) NOT = 0
                   MOVE "N" TO WS-LEAP
               END-IF
           END-IF.

       4000-CALC-INTEREST.
           MOVE CR-RATE TO WS-EFF-RATE
           IF CR-ACCT-TYPE = "S" AND CR-BALANCE >= 50000.00
               ADD 0.0025 TO WS-EFF-RATE
           END-IF
      *    Daily rate is deliberately truncated (no ROUNDED) to 8 dp.
           COMPUTE WS-DAILY-RATE = WS-EFF-RATE / 365
           IF CR-ACCT-TYPE = "C" AND CR-BALANCE < 0
      *        Overdraft charge: flat 1.5% of the (negative) balance.
               COMPUTE WS-INTEREST ROUNDED = CR-BALANCE * 0.015
                   ON SIZE ERROR
                       PERFORM 4900-SIZE-ERROR
               END-COMPUTE
           ELSE
               COMPUTE WS-INTEREST ROUNDED =
                       CR-BALANCE * WS-DAILY-RATE * CR-DAYS
                   ON SIZE ERROR
                       PERFORM 4900-SIZE-ERROR
               END-COMPUTE
           END-IF.

       4900-SIZE-ERROR.
           MOVE "OV" TO WS-REC-STATUS
           MOVE "SZ" TO WS-REASON.

       5000-CALC-FEES.
           EVALUATE TRUE
               WHEN CR-ACCT-TYPE = "C" AND CR-BALANCE < 0
                   MOVE 25.00 TO WS-FEE
               WHEN CR-ACCT-TYPE = "C" AND CR-BALANCE < 1000.00
                   MOVE 2.50 TO WS-FEE
               WHEN CR-ACCT-TYPE = "L"
                   COMPUTE WS-FEE ROUNDED = CR-BALANCE * 0.005
               WHEN OTHER
                   MOVE ZERO TO WS-FEE
           END-EVALUATE
      *    Loyalty: accounts open 10+ years pay no fees.
           IF CR-OPEN-DATE-N <= WS-LOYALTY-CUTOFF
               MOVE ZERO TO WS-FEE
           END-IF.

       6000-UPDATE-BALANCE.
           IF CR-ACCT-TYPE = "L"
               COMPUTE WS-NEW-BAL = CR-BALANCE + WS-INTEREST + WS-FEE
                   ON SIZE ERROR
                       PERFORM 4900-SIZE-ERROR
               END-COMPUTE
           ELSE
               COMPUTE WS-NEW-BAL = CR-BALANCE + WS-INTEREST - WS-FEE
                   ON SIZE ERROR
                       PERFORM 4900-SIZE-ERROR
               END-COMPUTE
           END-IF.

       7000-WRITE-DETAIL.
           MOVE CR-CUST-ID TO DL-CUST-ID
           MOVE WS-REC-STATUS TO DL-STATUS
           MOVE WS-REASON TO DL-REASON
           EVALUATE WS-REC-STATUS
               WHEN "OK"
                   ADD 1 TO WS-CNT-OK
                   ADD WS-INTEREST TO WS-TOT-INTEREST
                   ADD WS-FEE TO WS-TOT-FEES
                   MOVE WS-INTEREST TO DL-INTEREST
                   MOVE WS-FEE TO DL-FEE
                   MOVE WS-NEW-BAL TO DL-NEW-BAL
               WHEN "OV"
                   ADD 1 TO WS-CNT-OV
                   MOVE ZERO TO DL-INTEREST DL-FEE
                   MOVE CR-BALANCE TO DL-NEW-BAL
               WHEN OTHER
                   ADD 1 TO WS-CNT-RJ
                   MOVE ZERO TO DL-INTEREST DL-FEE DL-NEW-BAL
           END-EVALUATE
           WRITE RPT-REC FROM WS-DETAIL-LINE.

       8000-WRITE-TRAILER.
           MOVE WS-CNT-READ TO TL-READ
           MOVE WS-CNT-OK TO TL-OK
           MOVE WS-CNT-OV TO TL-OV
           MOVE WS-CNT-RJ TO TL-RJ
           MOVE WS-TOT-INTEREST TO TL-INTEREST
           MOVE WS-TOT-FEES TO TL-FEES
           WRITE RPT-REC FROM WS-TRAILER-LINE.

       9000-CLOSE-FILES.
           CLOSE CUST-FILE
           CLOSE RPT-FILE.
