"""sales_history.load_and_process_csv: names and birth years from raw sale result files."""
from pathlib import Path

import sales_history

HEADER = '"Sale","Session","Hip","Color","Sex","Name","Sire","Dam","Property Line","Purchaser","Price"\n'


def fasig_file(tmp_path: Path, rows: list[str]) -> Path:
    path = tmp_path / "Fasig-Tipton_Adena_Springs_Annual_Broodmare(2005).csv"
    path.write_text(HEADER + "".join(rows))
    return path


def test_fasig_named_mare_keeps_her_name_and_gets_no_guessed_year(tmp_path):
    """Hip 261 is the mare NAUGHTY N HAUGHTY, not a 2004 foal 'CRAFTY PROSPECTOR x IMPERIAL STAR (GB) '04'."""
    path = fasig_file(tmp_path, ['"2005 ADENA","11/10/05","261","B","M","NAUGHTY N HAUGHTY","CRAFTY PROSPECTOR",'
                                 '"IMPERIAL STAR (GB)","ADENA SPRINGS","CENTRAL VALLEY RANCHES",15000\n'])
    [lot] = sales_history.load_and_process_csv(path)
    assert lot["name"] == "NAUGHTY N HAUGHTY"
    assert lot["birth_year"] == ""


def test_fasig_unnamed_foal_is_named_sire_x_dam_year(tmp_path):
    path = tmp_path / "Fasig-Tipton_Kentucky October Yearlings (2019).csv"
    path.write_text(HEADER + '"OCT","1","0301","B","C","","ZOFFANY (IRE)","DAMSON (IRE)","HILL N DALE","JSM",95000\n')
    [lot] = sales_history.load_and_process_csv(path)
    assert lot["name"] == "ZOFFANY (IRE) x DAMSON (IRE) '18"
    assert lot["birth_year"] == "2018"
