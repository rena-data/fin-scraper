import json

import pytest
from data_processor import main as processor_main
from report_generator import generate_screener_html
from report_generator import main as report_main
from scraper import StockData
from snapshot_diff import diff_snapshots, load_snapshot


def _make_stock(
    code: str,
    name: str,
    *,
    market: str = "KOSPI",
    price: int = 50000,
    market_cap: int = 100000,
    foreign_ratio: float | None = 20.0,
    per: float | None = 12.0,
    roe: float | None = 12.0,
) -> dict:
    return {
        "code": code,
        "name": name,
        "market": market,
        "price": price,
        "change": 0,
        "change_pct": 0.0,
        "market_cap": market_cap,
        "shares": 1000,
        "foreign_ratio": foreign_ratio,
        "volume": 10000,
        "per": per,
        "roe": roe,
    }


def test_diff_snapshots_detects_undervalued_entry_and_exit_and_summary():
    prev = [
        # Already undervalued -> stays undervalued (neither entered nor exited)
        _make_stock("001", "유지종목", per=8.0, roe=15.0, market_cap=500000),
        # Not undervalued -> enters undervalued (PER <= 10, ROE >= 10)
        _make_stock("002", "신규진입", per=12.5, roe=14.0, market_cap=400000),
        # Undervalued -> exits because PER > 10
        _make_stock("003", "PER이탈", per=9.0, roe=12.0, market_cap=300000),
        # Undervalued -> exits because ROE < 10
        _make_stock("004", "ROE이탈", per=7.5, roe=11.0, market_cap=200000),
        # Undervalued -> removed/delisted in curr
        _make_stock("005", "상폐종목", per=6.0, roe=13.0, market_cap=100000),
    ]
    curr = [
        _make_stock("001", "유지종목", per=8.2, roe=15.1, market_cap=500000),
        _make_stock("002", "신규진입", per=9.5, roe=14.5, market_cap=400000),
        _make_stock("003", "PER이탈", per=10.5, roe=12.0, market_cap=300000),
        _make_stock("004", "ROE이탈", per=7.5, roe=9.9, market_cap=200000),
        # Newly added stock meeting criteria -> entered_undervalued with is_new=True
        _make_stock("006", "신규상장가치주", per=10.0, roe=10.0, market_cap=150000),
        # Newly added stock NOT meeting criteria (PER=0 excluded)
        _make_stock("007", "제로PER신규", per=0.0, roe=20.0, market_cap=120000),
    ]

    diff = diff_snapshots(prev, curr)

    assert [s["code"] for s in diff["entered_undervalued"]] == ["002", "006"]
    assert diff["entered_undervalued"][0]["is_new"] is False
    assert diff["entered_undervalued"][1]["is_new"] is True

    assert [s["code"] for s in diff["exited_undervalued"]] == ["005", "004", "003"]
    assert diff["exited_undervalued"][0]["is_removed"] is True
    assert diff["exited_undervalued"][1]["is_removed"] is False

    assert diff["summary"] == {
        "prev_count": 5,
        "curr_count": 6,
        "compared": 4,
        "added": 2,
        "removed": 1,
        "entered": 2,
        "exited": 3,
    }


def test_diff_snapshots_foreign_inflow_per_drop_and_rank_movers():
    prev = [
        _make_stock("A", "알파", market_cap=1000, foreign_ratio=10.0, per=20.0, roe=12.0),
        _make_stock("B", "베타", market_cap=800, foreign_ratio=25.0, per=15.0, roe=12.0),
        _make_stock("C", "감마", market_cap=600, foreign_ratio=5.0, per=30.0, roe=12.0),
        _make_stock("D", "델타", market_cap=400, foreign_ratio=40.0, per=10.0, roe=12.0),
        _make_stock("E", "엡실론", market_cap=200, foreign_ratio=None, per=18.0, roe=12.0),
    ]
    curr = [
        # A: cap 1000->500 (rank 1->4), foreign -2.0, PER 20->25 (increased)
        _make_stock("A", "알파", market_cap=500, foreign_ratio=8.0, per=25.0, roe=12.0),
        # B: cap 800->900 (rank 2->2, no climb), foreign +5.5, PER 15->12 (-3.0)
        _make_stock("B", "베타", market_cap=900, foreign_ratio=30.5, per=12.0, roe=12.0),
        # C: cap 600->1200 (rank 3->1, +2 climb), foreign +12.25, PER 30->18 (-12.0)
        _make_stock("C", "감마", market_cap=1200, foreign_ratio=17.25, per=18.0, roe=12.0),
        # D: cap 400->700 (rank 4->3, +1 climb), foreign +1.0, PER 10->-5 (dropped to negative -> excluded)
        _make_stock("D", "델타", market_cap=700, foreign_ratio=41.0, per=-5.0, roe=-2.0),
        # E: cap 200->450 (rank 5->5, no climb), foreign None->10 (excluded), PER 18->9 (-9.0)
        _make_stock("E", "엡실론", market_cap=450, foreign_ratio=10.0, per=9.0, roe=12.0),
    ]

    diff = diff_snapshots(prev, curr, top_n=2)

    assert [s["code"] for s in diff["top_foreign_inflow"]] == ["C", "B"]
    assert diff["top_foreign_inflow"][0]["foreign_diff"] == pytest.approx(12.25)
    assert diff["top_foreign_inflow"][1]["foreign_diff"] == pytest.approx(5.5)

    assert [s["code"] for s in diff["top_per_drop"]] == ["C", "E"]
    assert diff["top_per_drop"][0]["per_drop"] == pytest.approx(12.0)
    assert diff["top_per_drop"][0]["per_diff"] == pytest.approx(-12.0)
    assert diff["top_per_drop"][1]["per_drop"] == pytest.approx(9.0)

    assert [s["code"] for s in diff["rank_movers"]] == ["C", "D"]
    assert diff["rank_movers"][0]["prev_rank"] == 3
    assert diff["rank_movers"][0]["curr_rank"] == 1
    assert diff["rank_movers"][0]["rank_change"] == 2
    assert diff["rank_movers"][1]["rank_change"] == 1


def test_diff_snapshots_handles_none_missing_keys_string_numbers_and_name_fallback():
    prev = [
        # Missing code -> keyed by name, string numbers with commas/%
        {
            "name": "무코드종목",
            "market": "KOSPI",
            "market_cap": "100,000",
            "foreign_ratio": "12.5%",
            "per": "14.0",
            "roe": "11.5",
        },
        # Empty code & missing name -> safely skipped
        {"code": "", "name": None, "per": 5.0, "roe": 20.0},
        # Invalid string / NaN / bool values -> safely ignored
        {
            "code": "BAD1",
            "name": "이상치종목",
            "market_cap": "N/A",
            "foreign_ratio": float("nan"),
            "per": True,
            "roe": "invalid",
        },
        # StockData dataclass support
        StockData(
            code="DC01",
            name="데이터클래스",
            market="KOSDAQ",
            price=10000,
            change=0,
            change_pct=0.0,
            market_cap=50000,
            shares=500,
            foreign_ratio=5.0,
            volume=1000,
            per=15.0,
            roe=12.0,
        ),
    ]
    curr = [
        {
            "name": "무코드종목",
            "market": "KOSPI",
            "market_cap": "200,000",
            "foreign_ratio": "18.0%",
            "per": "8.5",
            "roe": "15.0",
        },
        {"code": "BAD1", "name": "이상치종목"},
        {
            "code": "DC01",
            "name": "데이터클래스",
            "market": "KOSDAQ",
            "market_cap": 300000,
            "foreign_ratio": 9.5,
            "per": 7.0,
            "roe": 16.0,
        },
    ]

    diff = diff_snapshots(prev, curr)

    assert diff["summary"]["compared"] == 3
    assert {s["name"] for s in diff["entered_undervalued"]} == {"무코드종목", "데이터클래스"}
    assert [s["name"] for s in diff["top_foreign_inflow"]] == ["무코드종목", "데이터클래스"]
    assert diff["top_foreign_inflow"][0]["foreign_diff"] == pytest.approx(5.5)
    assert diff["rank_movers"][0]["code"] == "DC01"
    assert diff["rank_movers"][0]["rank_change"] == 1


def test_diff_snapshots_empty_inputs():
    diff = diff_snapshots([], [])
    assert diff["entered_undervalued"] == []
    assert diff["exited_undervalued"] == []
    assert diff["top_foreign_inflow"] == []
    assert diff["top_per_drop"] == []
    assert diff["rank_movers"] == []
    assert diff["summary"]["compared"] == 0


def test_load_snapshot_json_and_csv(tmp_path):
    # 1. JSON with wrapper dict
    wrapped_json = tmp_path / "wrapped.json"
    wrapped_json.write_text(
        json.dumps(
            {
                "collected_at": "2026-06-01T15:30:00",
                "total_count": 1,
                "stocks": [_make_stock("005930", "삼성전자", per=8.5, roe=15.2)],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded_wrapped = load_snapshot(wrapped_json)
    assert len(loaded_wrapped) == 1
    assert loaded_wrapped[0]["code"] == "005930"
    assert loaded_wrapped[0]["per"] == pytest.approx(8.5)

    # 2. JSON with bare list
    list_json = tmp_path / "bare.json"
    list_json.write_text(
        json.dumps([_make_stock("000660", "SK하이닉스", per=None, roe=20.0)], ensure_ascii=False),
        encoding="utf-8",
    )
    loaded_list = load_snapshot(list_json)
    assert len(loaded_list) == 1
    assert loaded_list[0]["per"] is None
    assert loaded_list[0]["roe"] == pytest.approx(20.0)

    # 3. CSV with UTF-8-SIG and blank cells
    csv_path = tmp_path / "snap.csv"
    csv_path.write_text(
        "\ufeffcode,name,market,price,change,change_pct,market_cap,shares,foreign_ratio,volume,per,roe\n"
        "005930,삼성전자,KOSPI,75000,1500,2.04,4477336,5969783,55.12,12345678,8.5,18.2\n"
        "035420,NAVER,KOSPI,180000,0,0.0,295000,162408,,500000,,\n",
        encoding="utf-8",
    )
    loaded_csv = load_snapshot(csv_path)
    assert len(loaded_csv) == 2
    assert loaded_csv[0]["price"] == 75000
    assert loaded_csv[0]["foreign_ratio"] == pytest.approx(55.12)
    assert loaded_csv[1]["per"] is None
    assert loaded_csv[1]["foreign_ratio"] is None

    # 4. Error handling
    with pytest.raises(FileNotFoundError):
        load_snapshot(tmp_path / "missing.json")

    bad_ext = tmp_path / "snap.txt"
    bad_ext.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        load_snapshot(bad_ext)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text(json.dumps({"not_stocks": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_snapshot(bad_json)


def test_report_html_renders_diff_section_and_preserves_backward_compatibility():
    prev = [
        _make_stock("001", "진입주", market_cap=100000, foreign_ratio=10.0, per=14.0, roe=12.0),
        _make_stock("002", "이탈주", market_cap=300000, foreign_ratio=30.0, per=8.0, roe=15.0),
    ]
    curr = [
        _make_stock("001", "진입주", market_cap=400000, foreign_ratio=15.5, per=7.5, roe=16.0),
        _make_stock("002", "이탈주", market_cap=200000, foreign_ratio=28.0, per=13.0, roe=15.0),
    ]

    # Without diff_data: no diff section rendered
    html_plain = generate_screener_html(curr)
    assert "📈 스냅샷 변동 추적" not in html_plain
    assert 'id="snapshot-diff-section"' not in html_plain

    # With diff_data: section, badges, tables rendered with zero external URLs
    diff_data = diff_snapshots(prev, curr)
    html_diff = generate_screener_html(curr, diff_data=diff_data)
    assert "📈 스냅샷 변동 추적" in html_diff
    assert 'id="snapshot-diff-section"' in html_diff
    assert 'id="diff-entered-list"' in html_diff
    assert 'id="diff-exited-list"' in html_diff
    assert 'id="diff-foreign-table"' in html_diff
    assert 'id="diff-rank-table"' in html_diff
    assert "진입주" in html_diff
    assert "이탈주" in html_diff
    assert "+5.50%p" in html_diff
    assert "▲ +1" in html_diff
    assert "http://" not in html_diff
    assert "https://" not in html_diff


def test_diff_html_escapes_xss_payloads():
    xss_enter = '<script>alert("enter")</script>'
    xss_exit = '<img src=x onerror=alert("exit")>'

    prev = [
        _make_stock(
            '"><svg onload=alert(1)>',
            xss_enter,
            market_cap=100000,
            foreign_ratio=10.0,
            per=18.0,
            roe=12.0,
        ),
        _make_stock(
            "EXIT01",
            xss_exit,
            market_cap=300000,
            foreign_ratio=20.0,
            per=7.0,
            roe=15.0,
        ),
    ]
    curr = [
        _make_stock(
            '"><svg onload=alert(1)>',
            xss_enter,
            market_cap=500000,
            foreign_ratio=22.5,
            per=8.0,
            roe=16.0,
        ),
        _make_stock(
            "EXIT01",
            xss_exit,
            market_cap=200000,
            foreign_ratio=19.0,
            per=14.0,
            roe=15.0,
        ),
    ]

    diff_data = diff_snapshots(prev, curr)
    html_doc = generate_screener_html(curr, diff_data=diff_data)

    assert xss_enter not in html_doc
    assert xss_exit not in html_doc
    assert "<svg onload=alert(1)>" not in html_doc
    assert "&lt;script&gt;alert(&quot;enter&quot;)&lt;/script&gt;" in html_doc
    assert "&lt;img src=x onerror=alert(&quot;exit&quot;)&gt;" in html_doc


def test_cli_prev_flag_in_report_generator_and_data_processor(tmp_path, monkeypatch):
    prev_path = tmp_path / "prev.json"
    curr_path = tmp_path / "curr.json"
    prev_stocks = [
        _make_stock("001", "종목A", market_cap=100000, foreign_ratio=10.0, per=15.0, roe=12.0),
        _make_stock("002", "종목B", market_cap=200000, foreign_ratio=20.0, per=8.0, roe=15.0),
    ]
    curr_stocks = [
        _make_stock("001", "종목A", market_cap=300000, foreign_ratio=18.0, per=8.0, roe=15.0),
        _make_stock("002", "종목B", market_cap=150000, foreign_ratio=19.0, per=12.0, roe=15.0),
    ]
    prev_path.write_text(
        json.dumps({"collected_at": "2026-06-01", "total_count": 2, "stocks": prev_stocks}),
        encoding="utf-8",
    )
    curr_path.write_text(
        json.dumps({"collected_at": "2026-06-02", "total_count": 2, "stocks": curr_stocks}),
        encoding="utf-8",
    )

    # 1. report_generator CLI with --prev
    out1 = tmp_path / "report_with_diff.html"
    report_main(["--input", str(curr_path), "--prev", str(prev_path), "--output", str(out1)])
    assert out1.exists()
    html1 = out1.read_text(encoding="utf-8")
    assert "📈 스냅샷 변동 추적" in html1
    assert "+8.00%p" in html1

    # 2. data_processor CLI with --prev and --html-report
    import data_processor

    monkeypatch.setattr(data_processor, "save_screening_csv", lambda *args, **kwargs: None)
    out2 = tmp_path / "processor_with_diff.html"
    processor_main(
        [
            "--input",
            str(curr_path),
            "--prev",
            str(prev_path),
            "--html-report",
            str(out2),
        ]
    )
    assert out2.exists()
    html2 = out2.read_text(encoding="utf-8")
    assert "📈 스냅샷 변동 추적" in html2
    assert "종목A" in html2


def test_data_processor_loads_prev_before_overwriting_screening_csv(tmp_path, monkeypatch):
    import data_processor

    # Isolate output_dir inside tmp_path so save_screening_csv writes there
    monkeypatch.setattr(data_processor, "__file__", str(tmp_path / "data_processor.py"))
    out_dir = tmp_path / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Pre-existing screen_low_per.csv used as --prev (will be overwritten during run)
    prev_csv = out_dir / "screen_low_per.csv"
    prev_csv.write_text(
        "\ufeffcode,name,market,price,change_pct,market_cap,per,roe,foreign_ratio,volume\n"
        "001,기존저평가,KOSPI,50000,0.0,20000,7.0,15.0,10.0,10000\n",
        encoding="utf-8",
    )

    curr_path = tmp_path / "curr.json"
    curr_stocks = [
        # 001 exits undervalued (PER rose 7.0 -> 14.0) and has +9.50%p foreign inflow
        _make_stock("001", "기존저평가", market_cap=20000, foreign_ratio=19.5, per=14.0, roe=15.0),
        # 002 newly enters low-PER screening CSV
        _make_stock("002", "신규저평가", market_cap=25000, foreign_ratio=12.0, per=6.5, roe=14.0),
    ]
    curr_path.write_text(
        json.dumps({"collected_at": "2026-06-02", "total_count": 2, "stocks": curr_stocks}),
        encoding="utf-8",
    )

    report_path = tmp_path / "report.html"
    processor_main(
        [
            "--input",
            str(curr_path),
            "--prev",
            str(prev_csv),
            "--html-report",
            str(report_path),
        ]
    )

    # screen_low_per.csv was overwritten with curr low-PER results (only 002)
    overwritten = prev_csv.read_text(encoding="utf-8-sig")
    assert "신규저평가" in overwritten
    assert "기존저평가" not in overwritten

    # Yet the diff report still compared against the original pre-overwrite prev_csv
    html_doc = report_path.read_text(encoding="utf-8")
    assert "📈 스냅샷 변동 추적" in html_doc
    assert "+9.50%p" in html_doc
    assert "기존저평가" in html_doc
    assert "신규저평가" in html_doc
