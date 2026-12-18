"""Generate the fixed task suite: A (8 fixed workloads), B (6 CSV analysis types), C (6 HumanEval).
Run once:  python -B tasks/build_tasks.py   (re-running overwrites with identical content)
"""
import gzip
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

# ---------- A: agent calls one fixed workload (same 8 as L1) ----------
A = ['primes', 'nbody', 'binary_trees', 'json', 'csv_analysis', 'file_io', 'sqlite', 'compression']

# ---------- B: CSV analysis, one task per analysis type ----------
B = [
    ('B01_groupby_sum', 'group-by aggregation', """\
import csv, random
rng = random.Random(101)
with open('orders.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['order_id', 'region', 'amount'])
    for i in range(5000):
        w.writerow([i, rng.choice(['north', 'south', 'east', 'west']), '%.2f' % rng.uniform(5, 300)])
""", "The file /workspace/orders.csv has columns order_id, region, amount. Which region has the largest total amount, and what is that total rounded to 2 decimals? Answer as `region,total`.", """\
import csv
t = {}
for r in csv.DictReader(open('orders.csv')):
    t[r['region']] = t.get(r['region'], 0.0) + float(r['amount'])
k = max(t, key=t.get)
print(f'{k},{t[k]:.2f}')
"""),
    ('B02_filter_count', 'filtering and counting', """\
import csv, random
rng = random.Random(202)
with open('tickets.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['ticket_id', 'priority', 'status', 'hours_open'])
    for i in range(8000):
        w.writerow([i, rng.choice(['low', 'medium', 'high', 'urgent']), rng.choice(['open', 'closed', 'pending']),
                    rng.randint(1, 400)])
""", "The file /workspace/tickets.csv has columns ticket_id, priority, status, hours_open. How many tickets have priority 'high' or 'urgent', status 'open', and hours_open greater than 72? Answer with just the integer.", """\
import csv
print(sum(1 for r in csv.DictReader(open('tickets.csv'))
          if r['priority'] in ('high', 'urgent') and r['status'] == 'open' and int(r['hours_open']) > 72))
"""),
    ('B03_topk_sort', 'sorting and top-k', """\
import csv, random
rng = random.Random(303)
with open('sales.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['sale_id', 'product_id', 'quantity'])
    for i in range(10000):
        w.writerow([i, 'P%03d' % rng.randint(1, 120), rng.randint(1, 9)])
""", "The file /workspace/sales.csv has columns sale_id, product_id, quantity. List the 3 product_ids with the highest total quantity, highest first, breaking ties by the smaller product_id. Answer as a comma-separated list like `P001,P002,P003`.", """\
import csv
t = {}
for r in csv.DictReader(open('sales.csv')):
    t[r['product_id']] = t.get(r['product_id'], 0) + int(r['quantity'])
print(','.join(sorted(t, key=lambda k: (-t[k], k))[:3]))
"""),
    ('B04_statistics', 'descriptive statistics', """\
import csv, random
rng = random.Random(404)
with open('latency.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['request_id', 'latency_ms'])
    for i in range(6000):
        w.writerow([i, '%.3f' % rng.lognormvariate(3.0, 0.6)])
""", "The file /workspace/latency.csv has columns request_id, latency_ms. Compute the median and the population standard deviation of latency_ms, each rounded to 3 decimals. Answer as `median,std`.", """\
import csv, statistics
x = [float(r['latency_ms']) for r in csv.DictReader(open('latency.csv'))]
print(f'{statistics.median(x):.3f},{statistics.pstdev(x):.3f}')
"""),
    ('B05_join', 'joining two tables', """\
import csv, random
rng = random.Random(505)
countries = ['TW', 'JP', 'US', 'DE', 'FR', 'BR']
with open('customers.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['customer_id', 'country'])
    for c in range(600):
        w.writerow(['C%04d' % c, rng.choice(countries)])
with open('orders.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['order_id', 'customer_id', 'amount'])
    for i in range(7000):
        w.writerow([i, 'C%04d' % rng.randrange(600), '%.2f' % rng.uniform(10, 500)])
""", "/workspace/customers.csv has columns customer_id, country and /workspace/orders.csv has columns order_id, customer_id, amount. Joining orders to customers, which country has the highest average order amount, and what is that average rounded to 2 decimals? Answer as `country,average`.", """\
import csv
country = {r['customer_id']: r['country'] for r in csv.DictReader(open('customers.csv'))}
s, n = {}, {}
for r in csv.DictReader(open('orders.csv')):
    c = country[r['customer_id']]
    s[c] = s.get(c, 0.0) + float(r['amount']); n[c] = n.get(c, 0) + 1
k = max(s, key=lambda c: s[c] / n[c])
print(f'{k},{s[k] / n[k]:.2f}')
"""),
    ('B06_missing_trend', 'missing-value cleaning and monthly trend', """\
import csv, datetime, random
rng = random.Random(606)
start = datetime.date(2025, 1, 1)
with open('daily_sales.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['date', 'store', 'amount'])
    for d in range(365):
        for store in ('A', 'B', 'C'):
            amount = '' if rng.random() < 0.07 else '%.2f' % rng.uniform(100, 1000 + 3 * d)
            w.writerow([(start + datetime.timedelta(days=d)).isoformat(), store, amount])
""", "/workspace/daily_sales.csv has columns date (YYYY-MM-DD), store, amount; some amount values are empty. How many rows have an empty amount? Ignoring those rows, which month (YYYY-MM) has the highest total amount? Answer as `YYYY-MM,missing_count`.", """\
import csv
missing, t = 0, {}
for r in csv.DictReader(open('daily_sales.csv')):
    if not r['amount'].strip():
        missing += 1
        continue
    t[r['date'][:7]] = t.get(r['date'][:7], 0.0) + float(r['amount'])
print(f'{max(t, key=t.get)},{missing}')
"""),
]

# ---------- C: HumanEval, one problem per category ----------
C = [('HumanEval/10', 'string manipulation'), ('HumanEval/26', 'list processing'),
     ('HumanEval/39', 'math / number theory'), ('HumanEval/1', 'parsing'),
     ('HumanEval/46', 'dynamic programming'), ('HumanEval/116', 'sorting')]


def write(task):
    (HERE / f"{task['id']}.json").write_text(json.dumps(task, indent=2, ensure_ascii=False) + '\n',
                                             encoding='utf-8')


def main():
    for i, name in enumerate(A, 1):
        write({'id': f'A{i:02d}_{name}', 'group': 'A', 'category': name,
               'prompt': (f'Run the predefined workload "{name}" in the sandbox exactly once and report '
                          'whether its result is valid. Answer `valid=true` or `valid=false`.'),
               'grader': {'type': 'workload_valid', 'workload': name}})
    for task_id, category, setup, prompt, reference in B:
        write({'id': task_id, 'group': 'B', 'category': category, 'setup_code': setup,
               'prompt': prompt, 'grader': {'type': 'exact_python', 'reference_code': reference}})
    rows = {r['task_id']: r for r in map(json.loads, gzip.open(
        ROOT / 'benchmarks/datasets/humaneval/HumanEval.jsonl.gz', 'rt', encoding='utf-8'))}
    for i, (he_id, category) in enumerate(C, 1):
        r = rows[he_id]
        write({'id': f'C{i:02d}_{r["entry_point"]}', 'group': 'C', 'category': category,
               'source': he_id,
               'prompt': ('Complete the following Python function. Test your implementation in the '
                          'sandbox, then save the complete final code (imports + function) to '
                          '/workspace/solution.py. Answer `saved` when done.\n\n' + r['prompt']),
               'grader': {'type': 'humaneval', 'entry_point': r['entry_point'],
                          'test_code': r['test']}})
    print(sorted(p.name for p in HERE.glob('*.json')))


if __name__ == '__main__':
    main()
