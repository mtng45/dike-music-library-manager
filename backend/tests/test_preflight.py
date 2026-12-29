from __future__ import annotations

from pathlib import Path

from dmlm.scanner.preflight import check_root, mount_point_for


def test_mount_point_for() -> None:
    v = Path("/Volumes")
    assert mount_point_for(Path("/Volumes/SSD/iTunes/Music"), v) == Path("/Volumes/SSD")
    assert mount_point_for(Path("/Users/x/Music"), v) is None
    assert mount_point_for(Path("/Volumes"), v) is None


def test_plain_directory_ok(library: Path) -> None:
    assert check_root(library).ok


def test_missing_root_fails(tmp_path: Path) -> None:
    r = check_root(tmp_path / "nope")
    assert not r.ok
    assert "does not exist" in r.problems[0]


def test_stale_volume_directory_is_rejected(tmp_path: Path) -> None:
    """SSD 未接続時に残った /Volumes/DIKE_SSD_1 の空ディレクトリを再現する。"""
    fake_volumes = tmp_path / "Volumes"
    root = fake_volumes / "DIKE_SSD_1" / "iTunes" / "Music"
    root.mkdir(parents=True)
    r = check_root(root, volumes_dir=fake_volumes)
    assert not r.ok
    assert any("not mounted" in p for p in r.problems)


def test_symlink_root_is_rejected(library: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(library, target_is_directory=True)
    assert not check_root(link).ok


def test_real_mount_is_accepted() -> None:
    # "/" は常にマウントポイントなので、require_mount 経路の正常系をここで確認する
    r = check_root(Path("/"), volumes_dir=Path("/"), require_mount=False)
    assert r.ok
