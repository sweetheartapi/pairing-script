import os, sys, csv, random, unicodedata
from collections import Counter
from datetime import date

# ------------------ CLI ------------------
def parse_args(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Pairing Script – exclusions + coverage check")
    ap.add_argument("--seed", type=int, help="Random seed")
    ap.add_argument("--yes", action="store_true", help="Write CSV without asking")
    ap.add_argument("--dry-run", action="store_true", help="Do not write pairs.txt or CSV")
    ap.add_argument("--auto-merge", dest="auto_merge", action="store_true",
                    help="Auto-merge duplicate spellings into the first occurrence (merges Last Pair history)")
    ap.add_argument("--exclude", help="Comma/semicolon separated tokens to exclude (e.g. 'Novak; Petra')")
    return ap.parse_args(argv)

# ------------------ utils ----------------
def canon_name(s: str) -> str:
    s = (s or "").strip()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    return "".join(ch for ch in s if ch.isalnum())

# ------------------ data I/O -------------
def find_col(headers, candidates):
    lowered = {h.lower(): h for h in headers}
    for cand in candidates:
        if cand.lower() in lowered:
            return lowered[cand.lower()]
    return None

def load_roster(auto_merge=False):
    # pick a CSV in current directory (first match)
    csv_files = [f for f in os.listdir() if f.lower().endswith(".csv")]
    if not csv_files:
        raise FileNotFoundError("No CSV files found in current directory.")
    path_used = csv_files[0]

    with open(path_used, "r", encoding="utf-8-sig", newline="") as f:
        rdr = csv.DictReader(f)
        headers = rdr.fieldnames or []

        name_col = find_col(headers, ["Name"])
        team_in  = find_col(headers, ["Team", "DU"])
        country_in = find_col(headers, ["Country", "Location"])
        last_col = find_col(headers, ["Last Pair", "LastPair", "Last_Pair"])

        for col, label in [(name_col, "Name"), (team_in, "Team/DU"),
                           (country_in, "Country/Location"), (last_col, "Last Pair")]:
            if col is None:
                raise ValueError(f"CSV missing required column: {label}")

        raw_rows = [dict(r) for r in rdr]

    # normalize to internal keys (Name, Team, Country, Last Pair) — in memory only!!
    by_id = {}
    dup = []
    rows = []
    for r in raw_rows:
        name = (r.get(name_col, "") or "").strip()
        team = (r.get(team_in, "") or "").strip()
        country = (r.get(country_in, "") or "").strip()
        last = (r.get(last_col, "") or "").strip()
        if not name:
            continue
        pid = canon_name(name)
        if pid in by_id:
            if auto_merge:
                first = by_id[pid]
                s1 = set(x.strip() for x in first["Last Pair"].replace(";", ",").split(",") if x.strip())
                s2 = set(x.strip() for x in last.replace(";", ",").split(",") if x.strip())
                first["Last Pair"] = ", ".join(sorted(s1 | s2))
            else:
                dup.append((by_id[pid]["Name"], name))
                continue
        else:
            row = {"_id": pid, "Name": name, "Team": team, "Country": country, "Last Pair": last}
            by_id[pid] = row
            rows.append(row)

    if dup and not auto_merge:
        print("Duplicate persons (same person, different spelling). Fix or run with --auto-merge:")
        for a, b in dup:
            print(f"   - '{a}'  <=>  '{b}'")
        sys.exit(2)

    # keep original headers & where to write the Last Pair back
    headers_out = list(headers)
    mapping_back = {"name_col": name_col, "team_in": team_in, "country_in": country_in, "last_col": last_col}
    return rows, headers_out, path_used, mapping_back

def save_csv(path, rows, headers, mapping_back):
    # write back using the original headers; only Last Pair gets updated
    name_col = mapping_back["name_col"]
    team_in = mapping_back["team_in"]
    country_in = mapping_back["country_in"]
    last_col = mapping_back["last_col"]

    # Build a name->Last Pair map so we update the correct people
    name_to_last = {r["Name"]: r.get("Last Pair", "") for r in rows}

    out_rows = []
    for r in rows:
        # We don't know the original auxiliary fields if headers had extra columns;
        # So we initialize an empty row and fill known columns
        d = {h: "" for h in headers}
        d[name_col] = r["Name"]
        d[team_in] = r.get("Team", "")
        d[country_in] = r.get("Country", "")
        d[last_col] = name_to_last.get(r["Name"], "")
        out_rows.append(d)

    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        w.writerows(out_rows)

def parse_last_pairs(s):
    if not s:
        return set()
    return set(canon_name(p.strip()) for p in s.replace(";", ",").split(",") if p.strip())

# ---------------- pairing rules ----------
def can_pair(a, b, rule_level, history):
    if a["_id"] == b["_id"]:
        return False
    already = (b["_id"] in history.get(a["_id"], set())) or (a["_id"] in history.get(b["_id"], set()))
    if rule_level < 3 and already:
        return False
    if rule_level == 0:
        return (a["Team"] != b["Team"]) and (a["Country"] != b["Country"]) and (not already)
    elif rule_level == 1:
        return (a["Team"] != b["Team"]) and (not already)
    elif rule_level == 2:
        return (a["Country"] != b["Country"]) and (not already)
    else:
        return True

def build_pairs(rows, seed=None):
    rng = random.Random(seed)
    people = [dict(r) for r in rows]
    rng.shuffle(people)
    history = {p["_id"]: parse_last_pairs(p["Last Pair"]) for p in people}

    for rule_level in range(0, 4):
        unmatched = set(p["_id"] for p in people)
        pairs = []
        by_id = {p["_id"]: p for p in people}
        order = list(unmatched)
        rng.shuffle(order)

        while order:
            a_id = order.pop()
            if a_id not in unmatched:
                continue
            a = by_id[a_id]
            cands = [by_id[n] for n in unmatched if n != a_id and can_pair(a, by_id[n], rule_level, history)]

            def score(b):
                s = 0
                s += 2 if a["Team"] != b["Team"] else 0
                s += 2 if a["Country"] != b["Country"] else 0
                s += 0 if (b["_id"] in history[a["_id"]] or a["_id"] in history[b["_id"]]) else 2
                return s

            cands.sort(key=score, reverse=True)
            if cands:
                b = cands[0]
                pairs.append((a_id, b["_id"]))
                unmatched.discard(a_id); unmatched.discard(b["_id"])
            else:
                unmatched.discard(a_id)

        leftovers = list(unmatched)

        # 0 leftovers -> done
        if len(leftovers) == 0:
            return pairs, rule_level

        # 1 leftover -> turn best pair into a trio
        if len(leftovers) == 1:
            c_id = leftovers[0]
            best_i, best_sc = None, -1
            for i, pr in enumerate(pairs):
                a_id, b_id = pr
                a, b, c = by_id[a_id], by_id[b_id], by_id[c_id]

                def pair_score(x, y):
                    s = 0
                    s += 2 if x["Team"] != y["Team"] else 0
                    s += 2 if x["Country"] != y["Country"] else 0
                    s += 0 if (y["_id"] in history[x["_id"]] or x["_id"] in history[y["_id"]]) else 2
                    return s

                sc = pair_score(a, c) + pair_score(b, c)
                if sc > best_sc:
                    best_sc, best_i = sc, i
            if best_i is not None:
                a_id, b_id = pairs[best_i]
                pairs[best_i] = (a_id, b_id, c_id)
                return pairs, rule_level

        # more leftovers:
        if rule_level < 3:
            # relax rules and try again
            continue

        # at the most relaxed level: pair all leftovers arbitrarily (best-effort),
        # and if odd, add the last one to the best existing pair
        rng.shuffle(leftovers)
        while len(leftovers) >= 2:
            x = leftovers.pop()
            y = leftovers.pop()
            pairs.append((x, y))
        if leftovers:
            c_id = leftovers.pop()
            best_i, best_sc = None, -1
            for i, pr in enumerate(pairs):
                a_id, b_id = pr[:2]  # handle existing pairs; triads ok (use first two)
                a, b, c = by_id[a_id], by_id[b_id], by_id[c_id]

                def pair_score(x, y):
                    s = 0
                    s += 2 if x["Team"] != y["Team"] else 0
                    s += 2 if x["Country"] != y["Country"] else 0
                    s += 0 if (y["_id"] in history[x["_id"]] or x["_id"] in history[y["_id"]]) else 2
                    return s

                sc = pair_score(a, c) + pair_score(b, c)
                if sc > best_sc:
                    best_sc, best_i = sc, i
            a_id, b_id = pairs[best_i][:2]
            pairs[best_i] = (a_id, b_id, c_id)
        return pairs, rule_level

    return pairs, 3  # shouldn’t happen

# -------- exclusions ----------
def id2name(rows): 
    return {r["_id"]: r["Name"] for r in rows}

def interactive_exclusions(rows):
    try:
        ans = input("Exclude anyone for this month? [y/N]: ").strip().lower()
    except EOFError:
        return set()
    if ans not in ("y", "yes"):
        return set()
    id_map = {r["_id"]: r["Name"] for r in rows}
    while True:
        raw = input("Enter partial name(s), comma-separated: ").strip()
        tokens = [t.strip() for t in raw.replace(";", ",").split(",") if t.strip()]
        if not tokens:
            return set()
        wanted = set()
        for tok in tokens:
            ntok = canon_name(tok)
            wanted.update(pid for pid, disp in id_map.items() if ntok and ntok in pid)
        if not wanted:
            if input("No matches. Try again? [y/N]: ").strip().lower() in ("y", "yes"):
                continue
            return set()
        print("Excluding:", ", ".join(id_map[i] for i in sorted(wanted)))
        if input("Is that correct? [Y/n]: ").strip().lower() in ("", "y", "yes"):
            return wanted

def apply_exclusions(rows, excluded_ids):
    if not excluded_ids:
        return rows
    keep = [r for r in rows if r["_id"] not in excluded_ids]
    removed = [r["Name"] for r in rows if r["_id"] in excluded_ids]
    print(f"Excluded {len(removed)} person(s): " + ", ".join(removed))
    return keep

# ------ coverage validation ------
def validate_coverage(rows_for_run, pairs):
    ids_in = [r["_id"] for r in rows_for_run]
    counter = Counter(pid for pr in pairs for pid in pr)
    missing = sorted(set(ids_in) - set(counter.keys()))
    over = sorted(pid for pid, c in counter.items() if c > 1)
    if missing or over:
        id_map = {r["_id"]: r["Name"] for r in rows_for_run}
        print("Coverage validation failed:")
        if missing: print("  - Missing in output:", ", ".join(id_map[i] for i in missing))
        if over:    print("  - Appears more than once:", ", ".join(f"{id_map[i]}(x{counter[i]})" for i in over))
        return False
    return True

# -------- history + output ----------
def update_last_pairs(rows, pairs):
    id_to_name = id2name(rows)
    last_map = {r["Name"]: r.get("Last Pair", "") for r in rows}
    for pr in pairs:
        for pid in pr:
            others = [id_to_name[o] for o in pr if o != pid]
            me = id_to_name[pid]
            cur = set(p.strip() for p in last_map.get(me, "").replace(";", ",").split(",") if p.strip())
            cur.update(others)
            last_map[me] = ", ".join(sorted(cur))
    for r in rows:
        r["Last Pair"] = last_map.get(r["Name"], r.get("Last Pair", ""))
    return rows

def print_pairs(rows, pairs):
    names = id2name(rows)
    print("\nProposed Coffee Talk pairs:\n")
    for pr in pairs:
        disp = [names[i] for i in pr]
        print("  • " + "  —  ".join(disp))
    print("")

def save_pairs_txt(rows, pairs, rule_level, txt_path="pairs.txt"):
    names = id2name(rows)
    today = date.today().isoformat()
    with open(txt_path, "a", encoding="utf-8") as f:
        hdr = f"Coffee Talk pairs for {today} (rule level used: {rule_level})"
        f.write(hdr + "\n" + "=" * len(hdr) + "\n")
        for pr in pairs:
            f.write("- " + "  —  ".join(names[i] for i in pr) + "\n")
        f.write("\n")

def ask_confirm(prompt="Write these pairs to CSV (column 'Last Pair')? [y/N]: "):
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False

# ------------------ main -----------------
def main(argv=None):
    args = parse_args(argv or sys.argv[1:])
    rows, headers, csv_path, mapping_back = load_roster(auto_merge=args.auto_merge)

    # exclusions (CLI / interactive)
    excluded = set()
    if args.exclude:
        id_map = {r["_id"]: r["Name"] for r in rows}
        tokens = [t.strip() for t in args.exclude.replace(";", ",").split(",") if t.strip()]
        for tok in tokens:
            ntok = canon_name(tok)
            excluded.update(pid for pid in id_map if ntok and ntok in pid)
        if excluded:
            print("Excluding (CLI): " + ", ".join(id_map[i] for i in sorted(excluded)))
    else:
        excluded = interactive_exclusions(rows)

    rows_for_run = apply_exclusions(rows, excluded)

    pairs, rule_level = build_pairs(rows_for_run, seed=args.seed)
    print_pairs(rows_for_run, pairs)
    print(f"Rule level used: {rule_level} (0=strict … 3=most relaxed)")
    print(f"CSV: {csv_path}\n")

    if not validate_coverage(rows_for_run, pairs):
        print("Aborting: coverage issue detected (no files written).")
        return 2

    if args.dry_run:
        print("Dry run: nothing written (no pairs.txt, no CSV update).")
        return 0

    save_pairs_txt(rows_for_run, pairs, rule_level, txt_path="pairs.txt")
    print("Appended proposed pairs to pairs.txt")

    if args.yes or ask_confirm():
        updated_rows = update_last_pairs(rows, pairs)  # update full roster's histories
        save_csv(csv_path, updated_rows, headers, mapping_back)
        print(f"CSV updated: {csv_path}")
    else:
        print("CSV was NOT updated (pairs kept only in pairs.txt).")

    print(f"Generated {len(pairs)} groups. Done.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
