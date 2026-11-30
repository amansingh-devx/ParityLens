import sys
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP


def is_numeric_balance(s):
    if len(s) != 10:
        return False
    if s[0] not in ('+', '-'):
        return False
    return s[1:].isdigit()


def check_leap(yyyy):
    if yyyy % 4 == 0:
        if yyyy % 100 == 0 and yyyy % 400 != 0:
            return False
        return True
    return False


def get_days_in_month(yyyy, mm):
    if mm == 2:
        return 29 if check_leap(yyyy) else 28
    elif mm in (4, 6, 9, 11):
        return 30
    else:
        return 31


def fmt_12(val):
    return f"{val:12.2f}"


def main():
    if len(sys.argv) < 3:
        sys.exit(1)

    input_path = sys.argv[1]
    output_path = sys.argv[2]

    try:
        infile = open(input_path, 'r', encoding='utf-8', errors='replace')
    except Exception:
        print("INTCALC: CANNOT OPEN INPUT, STATUS=35")
        sys.exit(12)

    try:
        outfile = open(output_path, 'w', encoding='utf-8', newline='\n')
    except Exception:
        print("INTCALC: CANNOT OPEN OUTPUT, STATUS=30")
        infile.close()
        sys.exit(12)

    ws_cnt_read = 0
    ws_cnt_ok = 0
    ws_cnt_ov = 0
    ws_cnt_rj = 0

    ws_tot_interest = Decimal('0.00')
    ws_tot_fees = Decimal('0.00')

    ws_run_date = 20261130
    ws_loyalty_cutoff = 20161130

    for raw_line in infile:
        if raw_line.endswith('\r\n'):
            line = raw_line[:-2]
        elif raw_line.endswith('\n') or raw_line.endswith('\r'):
            line = raw_line[:-1]
        else:
            line = raw_line

        ws_cnt_read += 1

        in_status = "00" if len(line) == 35 else "04"

        cust_id = line[0:8].ljust(8)
        acct_type = line[8:9] if len(line) >= 9 else ' '
        balance_str = line[9:19] if len(line) >= 19 else ''
        rate_str = line[19:24] if len(line) >= 24 else ''
        open_date_str = line[24:32] if len(line) >= 32 else ''
        days_str = line[32:35] if len(line) >= 35 else ''

        rec_status = "OK"
        reason = "  "
        interest = Decimal('0.00')
        fee = Decimal('0.00')
        new_bal = Decimal('0.00')

        # 3100-VALIDATE-RECORD
        if in_status in ("04", "06"):
            reason = "LN"
        elif (not is_numeric_balance(balance_str)) or \
             (not (len(rate_str) == 5 and rate_str.isdigit())) or \
             (not (len(days_str) == 3 and days_str.isdigit())):
            reason = "NM"
        elif acct_type not in ("S", "C", "L"):
            reason = "AT"
        elif not (len(open_date_str) == 8 and open_date_str.isdigit()):
            reason = "DT"
        else:
            # 3200-VALIDATE-DATE
            open_yyyy = int(open_date_str[0:4])
            open_mm = int(open_date_str[4:6])
            open_dd = int(open_date_str[6:8])
            open_date_n = int(open_date_str)

            if open_yyyy < 1900 or open_mm < 1 or open_mm > 12:
                reason = "DT"
            else:
                dim = get_days_in_month(open_yyyy, open_mm)
                if open_dd < 1 or open_dd > dim:
                    reason = "DT"
                elif open_date_n > ws_run_date:
                    reason = "FD"

        if reason != "  ":
            rec_status = "RJ"

        balance = Decimal('0.00')
        open_date_n = 0

        if rec_status == "OK":
            bal_cents = int(balance_str[1:])
            if balance_str[0] == '-':
                bal_cents = -bal_cents
            balance = Decimal(bal_cents) / Decimal('100')

            rate_val = Decimal(rate_str) / Decimal('10000')
            days_val = Decimal(days_str)
            open_date_n = int(open_date_str)

            # 4000-CALC-INTEREST
            eff_rate = rate_val
            if acct_type == 'S' and balance >= Decimal('50000.00'):
                eff_rate += Decimal('0.0025')

            raw_daily = eff_rate / Decimal('365')
            daily_rate = raw_daily.quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)

            if acct_type == 'C' and balance < Decimal('0'):
                raw_int = balance * Decimal('0.015')
            else:
                raw_int = balance * daily_rate * days_val

            interest = raw_int.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            if abs(interest) > Decimal('9999999.99'):
                rec_status = "OV"
                reason = "SZ"

        if rec_status == "OK":
            # 5000-CALC-FEES
            if acct_type == 'C' and balance < Decimal('0'):
                fee = Decimal('25.00')
            elif acct_type == 'C' and balance < Decimal('1000.00'):
                fee = Decimal('2.50')
            elif acct_type == 'L':
                raw_fee = balance * Decimal('0.005')
                fee = raw_fee.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            else:
                fee = Decimal('0.00')

            if open_date_n <= ws_loyalty_cutoff:
                fee = Decimal('0.00')

        if rec_status == "OK":
            # 6000-UPDATE-BALANCE
            if acct_type == 'L':
                new_bal = balance + interest + fee
            else:
                new_bal = balance + interest - fee

            if abs(new_bal) > Decimal('9999999.99'):
                rec_status = "OV"
                reason = "SZ"

        # 7000-WRITE-DETAIL
        if rec_status == "OK":
            ws_cnt_ok += 1
            ws_tot_interest += interest
            ws_tot_fees += fee
            dl_interest = interest
            dl_fee = fee
            dl_new_bal = new_bal
        elif rec_status == "OV":
            ws_cnt_ov += 1
            dl_interest = Decimal('0.00')
            dl_fee = Decimal('0.00')
            dl_new_bal = balance
        else:
            ws_cnt_rj += 1
            dl_interest = Decimal('0.00')
            dl_fee = Decimal('0.00')
            dl_new_bal = Decimal('0.00')

        dl_line = f"{cust_id:<8} {rec_status:<2} {reason:<2} {fmt_12(dl_interest)} {fmt_12(dl_fee)} {fmt_12(dl_new_bal)}"
        outfile.write(dl_line + '\n')

    infile.close()

    # 8000-WRITE-TRAILER
    tl_line = f"TRAILER READ={ws_cnt_read:06d} OK={ws_cnt_ok:06d} OV={ws_cnt_ov:06d} RJ={ws_cnt_rj:06d} INT={ws_tot_interest:15.2f} FEE={ws_tot_fees:15.2f}"
    outfile.write(tl_line + '\n')

    outfile.close()


if __name__ == '__main__':
    main()
