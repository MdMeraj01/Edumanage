from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import func, extract
from extensions import db
from app.models import Payment, Expense, ExpenseCategory, SalaryPayment, Branch, PAYMENT_MODES

ZERO = Decimal("0.00")


def _d(v):
    return Decimal(v or 0).quantize(Decimal("0.01"))


def summary(start, end, branch_id=None):
    """Cash-basis money in and out between two dates."""
    pq = db.session.query(Payment.mode, func.sum(Payment.amount - Payment.refunded_amount)).filter(
        Payment.status == "active", Payment.paid_on >= start, Payment.paid_on <= end)
    eq = db.session.query(ExpenseCategory.name, func.sum(Expense.amount)).join(
        Expense, Expense.category_id == ExpenseCategory.id).filter(
        Expense.status == "active", Expense.expense_date >= start, Expense.expense_date <= end)
    sq = db.session.query(func.sum(SalaryPayment.amount)).filter(
        SalaryPayment.status == "active", SalaryPayment.paid_on >= start, SalaryPayment.paid_on <= end)
    if branch_id:
        pq, eq, sq = (pq.filter(Payment.branch_id == branch_id), eq.filter(Expense.branch_id == branch_id),
                      sq.filter(SalaryPayment.branch_id == branch_id))
    by_mode = {m: _d(v) for m, v in pq.group_by(Payment.mode).all()}
    by_cat = sorted(((n, _d(v)) for n, v in eq.group_by(ExpenseCategory.name).all()), key=lambda x: -x[1])
    salary = _d(sq.scalar())
    income = sum(by_mode.values(), ZERO)
    spent = sum((v for _, v in by_cat), ZERO)
    return {"income": income, "by_mode": [(label, by_mode.get(m, ZERO)) for m, label in PAYMENT_MODES if by_mode.get(m)],
            "expenses": spent, "by_category": by_cat, "salary": salary, "total_out": spent + salary,
            "profit": income - spent - salary}


def monthly_series(end_month, count=6, branch_id=None):
    """[(label, income, expenses incl. salary)] for the last `count` months ending at end_month."""
    y, m = end_month.year, end_month.month
    months = []
    for _ in range(count):
        months.append(date(y, m, 1))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    start = months[0]
    end = date(end_month.year + (end_month.month == 12), end_month.month % 12 + 1, 1) - timedelta(days=1)

    pq = db.session.query(extract("year", Payment.paid_on), extract("month", Payment.paid_on),
                          func.sum(Payment.amount - Payment.refunded_amount)).filter(
        Payment.status == "active", Payment.paid_on >= start, Payment.paid_on <= end)
    eq = db.session.query(extract("year", Expense.expense_date), extract("month", Expense.expense_date),
                          func.sum(Expense.amount)).filter(
        Expense.status == "active", Expense.expense_date >= start, Expense.expense_date <= end)
    sq = db.session.query(extract("year", SalaryPayment.paid_on), extract("month", SalaryPayment.paid_on),
                          func.sum(SalaryPayment.amount)).filter(
        SalaryPayment.status == "active", SalaryPayment.paid_on >= start, SalaryPayment.paid_on <= end)
    if branch_id:
        pq, eq, sq = (pq.filter(Payment.branch_id == branch_id), eq.filter(Expense.branch_id == branch_id),
                      sq.filter(SalaryPayment.branch_id == branch_id))

    inc = {(int(yr), int(mo)): _d(v) for yr, mo, v in pq.group_by(
        extract("year", Payment.paid_on), extract("month", Payment.paid_on)).all()}
    exp = {(int(yr), int(mo)): _d(v) for yr, mo, v in eq.group_by(
        extract("year", Expense.expense_date), extract("month", Expense.expense_date)).all()}
    sal = {(int(yr), int(mo)): _d(v) for yr, mo, v in sq.group_by(
        extract("year", SalaryPayment.paid_on), extract("month", SalaryPayment.paid_on)).all()}

    return [(d.strftime("%b %Y"), inc.get((d.year, d.month), ZERO),
             exp.get((d.year, d.month), ZERO) + sal.get((d.year, d.month), ZERO))
            for d in months]


def branch_comparison(start, end):
    branches = Branch.query.order_by(Branch.name).all()
    if not branches:
        return []
    inc_by = {bid: _d(v) for bid, v in db.session.query(
        Payment.branch_id, func.sum(Payment.amount - Payment.refunded_amount)).filter(
        Payment.status == "active", Payment.paid_on >= start, Payment.paid_on <= end).group_by(Payment.branch_id).all()}
    exp_by = {bid: _d(v) for bid, v in db.session.query(
        Expense.branch_id, func.sum(Expense.amount)).filter(
        Expense.status == "active", Expense.expense_date >= start, Expense.expense_date <= end).group_by(Expense.branch_id).all()}
    sal_by = {bid: _d(v) for bid, v in db.session.query(
        SalaryPayment.branch_id, func.sum(SalaryPayment.amount)).filter(
        SalaryPayment.status == "active", SalaryPayment.paid_on >= start, SalaryPayment.paid_on <= end).group_by(SalaryPayment.branch_id).all()}
    rows = []
    for b in branches:
        inc = inc_by.get(b.id, ZERO)
        exp = exp_by.get(b.id, ZERO)
        sal = sal_by.get(b.id, ZERO)
        rows.append({"branch": b, "income": inc, "expenses": exp, "salary": sal,
                     "total_out": exp + sal, "profit": inc - exp - sal})
    return rows
