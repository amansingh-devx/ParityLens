import sys
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN

# Global counters and totals matching COBOL WORKING-STORAGE
ws_cnt_read = 0
ws_cnt_ok = 0
ws_cnt_ov = 0
ws_cnt_rj = 0
ws_tot_interest = Decimal('0.00')
ws_tot_fees = Decimal('0.00')

WS_RUN_DATE = 20261130
WS_LOYALTY_CUTOFF = 20161130
current_line = None

def format_cobol_minus(val: Decimal, int_places: int) -> str:
    """Formats a Decimal value matching COBOL PIC -(int_places)9.99 pattern."""
    is_neg = val < 0
    abs_val = abs(val).quantize(Decimal('0.01'))
    s = f"{abs_val:.2f}"
    int_str, frac_str = s.split('.')
    num_str = f"-{int_str}" if is_neg else int_str
    total_int_width = int_places + 1
    formatted_int = num_str.rjust(total_int_width)
    return f"{formatted_int}.{frac_str}"

# COBOL 204-212: 3400-CHECK-LEAP
def check_leap(open_yyyy: int) -> str:
    ws_leap = "N"
    if open_yyyy % 4 == 0:
        ws_leap = "Y"
        if open_yyyy % 100 == 0 and open_yyyy % 400 != 0:
            ws_leap = "N"
    return ws_leap

# COBOL 189-202: 3300-DAYS-IN-MONTH
def days_in_month(open_mm: int, open_yyyy: int) -> int:
    if open_mm == 2:
        ws_leap = check_leap(open_yyyy)
        return 29 if ws_leap == "Y" else 28
    elif open_mm in (4, 6, 9, 11):
        return 30
    else:
        return 31

# COBOL 175-187: 3200-VALIDATE-DATE
def validate_date(open_yyyy: int, open_mm: int, open_dd: int, open_date_n: int) -> str:
    if open_yyyy < 1900 or open_mm < 1 or open_mm > 12:
        return "DT"
    dim = days_in_month(open_mm, open_yyyy)
    if open_dd < 1 or open_dd > dim:
        return "DT"
    if open_date_n > WS_RUN_DATE:
        return "FD"
    return "  "

# COBOL 156-174: 3100-VALIDATE-RECORD
def validate_record(rec_str: str, in_status: str) -> tuple[str, str, Decimal, Decimal, int, int]:
    ws_reason = "  "
    balance = Decimal('0.00')
    rate = Decimal('0.0000')
    days = 0
    open_date_n = 0

    if in_status in ("04", "06"):
        ws_reason = "LN"
    else:
        raw_bal = rec_str[9:19]
        raw_rate = rec_str[19:24]
        raw_date = rec_str[24:32]
        raw_days = rec_str[32:35]
        acct_type = rec_str[8:9]

        bal_ok = len(raw_bal) == 10 and raw_bal[0] in ('+', '-') and raw_bal[1:].isdigit()
        rate_ok = len(raw_rate) == 5 and raw_rate.isdigit()
        days_ok = len(raw_days) == 3 and raw_days.isdigit()

        if not (bal_ok and rate_ok and days_ok):
            ws_reason = "NM"
        elif acct_type not in ("S", "C", "L"):
            ws_reason = "AT"
        elif not (len(raw_date) == 8 and raw_date.isdigit()):
            ws_reason = "DT"
        else:
            open_yyyy = int(raw_date[0:4])
            open_mm = int(raw_date[4:6])
            open_dd = int(raw_date[6:8])
            open_date_n = int(raw_date)
            ws_reason = validate_date(open_yyyy, open_mm, open_dd, open_date_n)

            balance = Decimal(raw_bal[0] + raw_bal[1:8] + '.' + raw_bal[8:10])
            rate = Decimal(raw_rate[0] + '.' + raw_rate[1:])
            days = int(raw_days)

    rec_status = "RJ" if ws_reason != "  " else "OK"
    return rec_status, ws_reason, balance, rate, days, open_date_n

# COBOL 235-237: 4900-SIZE-ERROR
def size_error() -> tuple[str, str]:
    return "OV", "SZ"

# COBOL 214-233: 4000-CALC-INTEREST
def calc_interest(cr_rate: Decimal, cr_acct_type: str, cr_balance: Decimal, cr_days: int) -> tuple[str, str, Decimal]:
    ws_eff_rate = cr_rate
    if cr_acct_type == "S" and cr_balance >= Decimal('50000.00'):
        ws_eff_rate += Decimal('0.0025')

    ws_daily_rate = (ws_eff_rate / Decimal('365')).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)

    if cr_acct_type == "C" and cr_balance < 0:
        interest = (cr_balance * Decimal('0.015')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    else:
        interest = (cr_balance * ws_daily_rate * Decimal(cr_days)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    if abs(interest) > Decimal('9999999.99'):
        status, reason = size_error()
        return status, reason, Decimal('0.00')

    return "OK", "  ", interest

# COBOL 239-253: 5000-CALC-FEES
def calc_fees(cr_acct_type: str, cr_balance: Decimal, cr_open_date_n: int) -> Decimal:
    if cr_acct_type == "C" and cr_balance < 0:
        ws_fee = Decimal('25.00')
    elif cr_acct_type == "C" and cr_balance < Decimal('1000.00'):
        ws_fee = Decimal('2.50')
    elif cr_acct_type == "L":
        ws_fee = (cr_balance * Decimal('0.005')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    else:
        ws_fee = Decimal('0.00')

    if cr_open_date_n <= WS_LOYALTY_CUTOFF:
        ws_fee = Decimal('0.00')

    return ws_fee

# COBOL 255-266: 6000-UPDATE-BALANCE
def update_balance(cr_acct_type: str, cr_balance: Decimal, ws_interest: Decimal, ws_fee: Decimal) -> tuple[str, str, Decimal]:
    if cr_acct_type == "L":
        ws_new_bal = cr_balance + ws_interest + ws_fee
    else:
        ws_new_bal = cr_balance + ws_interest - ws_fee

    if abs(ws_new_bal) > Decimal('9999999.99'):
        status, reason = size_error()
        return status, reason, Decimal('0.00')

    return "OK", "  ", ws_new_bal

# COBOL 268-288: 7000-WRITE-DETAIL
def write_detail(cust_id: str, status: str, reason: str, balance: Decimal, interest: Decimal, fee: Decimal, new_bal: Decimal) -> str:
    global ws_cnt_ok, ws_cnt_ov, ws_cnt_rj, ws_tot_interest, ws_tot_fees
    dl_cust_id = cust_id.ljust(8)[:8]
    dl_status = status.ljust(2)[:2]
    dl_reason = reason.ljust(2)[:2]

    if status == "OK":
        ws_cnt_ok += 1
        ws_tot_interest += interest
        ws_tot_fees += fee
        dl_interest = format_cobol_minus(interest, 8)
        dl_fee = format_cobol_minus(fee, 8)
        dl_new_bal = format_cobol_minus(new_bal, 8)
    elif status == "OV":
        ws_cnt_ov += 1
        dl_interest = format_cobol_minus(Decimal('0.00'), 8)
        dl_fee = format_cobol_minus(Decimal('0.00'), 8)
        dl_new_bal = format_cobol_minus(balance, 8)
    else:
        ws_cnt_rj += 1
        dl_interest = format_cobol_minus(Decimal('0.00'), 8)
        dl_fee = format_cobol_minus(Decimal('0.00'), 8)
        dl_new_bal = format_cobol_minus(Decimal('0.00'), 8)

    line = f"{dl_cust_id} {dl_status} {dl_reason} {dl_interest} {dl_fee} {dl_new_bal}"
    return line.rstrip(' ') + '\n'

# COBOL 138-152: 3000-PROCESS-RECORD
def process_record(line_str: str, in_status: str) -> str:
    rec_str = line_str[:35].ljust(35)
    cust_id = rec_str[0:8]
    acct_type = rec_str[8:9]

    rec_status, reason, balance, rate, days, open_date_n = validate_record(rec_str, in_status)
    interest = Decimal('0.00')
    fee = Decimal('0.00')
    new_bal = Decimal('0.00')

    if rec_status == "OK":
        rec_status, reason, interest = calc_interest(rate, acct_type, balance, days)
    if rec_status == "OK":
        fee = calc_fees(acct_type, balance, open_date_n)
    if rec_status == "OK":
        rec_status, reason, new_bal = update_balance(acct_type, balance, interest, fee)

    return write_detail(cust_id, rec_status, reason, balance, interest, fee, new_bal)

# COBOL 290-297: 8000-WRITE-TRAILER
def write_trailer() -> str:
    tl_read = f"{ws_cnt_read:06d}"
    tl_ok = f"{ws_cnt_ok:06d}"
    tl_ov = f"{ws_cnt_ov:06d}"
    tl_rj = f"{ws_cnt_rj:06d}"
    tl_int = format_cobol_minus(ws_tot_interest, 11)
    tl_fee = format_cobol_minus(ws_tot_fees, 11)
    line = f"TRAILER READ={tl_read} OK={tl_ok} OV={tl_ov} RJ={tl_rj} INT={tl_int} FEE={tl_fee}"
    return line.rstrip(' ') + '\n'

# COBOL 106-121: 1000-OPEN-FILES
def open_files(input_path: str, output_path: str):
    try:
        infile = open(input_path, 'r', newline='')
    except Exception:
        print("INTCALC: CANNOT OPEN INPUT, STATUS=35")
        sys.exit(12)

    try:
        outfile = open(output_path, 'w', newline='')
    except Exception:
        print("INTCALC: CANNOT OPEN OUTPUT, STATUS=30")
        infile.close()
        sys.exit(12)

    return infile, outfile

# COBOL 299-301: 9000-CLOSE-FILES
def close_files(infile, outfile):
    infile.close()
    outfile.close()

# COBOL 123-136: 2000-READ-CUST
def read_cust(infile):
    global ws_cnt_read, current_line
    if current_line is None:
        line = infile.readline()
        if not line:
            return None, "EOF"
        if line.endswith('\n'):
            line = line[:-1]
            if line.endswith('\r'):
                line = line[:-1]
        current_line = line

    ws_cnt_read += 1
    if len(current_line) > 35:
        rec_str = current_line[:35]
        current_line = current_line[35:]
        return rec_str, "04"
    else:
        rec_str = current_line.ljust(35)
        current_line = None
        return rec_str, "00"

# COBOL 095-104: 0000-MAIN
def main():
    if len(sys.argv) < 3:
        sys.exit(1)
    input_path = sys.argv[1]
    output_path = sys.argv[2]

    infile, outfile = open_files(input_path, output_path)

    raw_line, status = read_cust(infile)
    while status != "EOF":
        out_line = process_record(raw_line, status)
        outfile.write(out_line)
        raw_line, status = read_cust(infile)

    trailer = write_trailer()
    outfile.write(trailer)
    close_files(infile, outfile)

if __name__ == '__main__':
    main()
