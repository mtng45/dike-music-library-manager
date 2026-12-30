from __future__ import annotations

from pathlib import Path

from dmlm.scanner.preflight import check_root, mount_point_for
from dmlm.scanner.walker import DirIdentity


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


# ---- 中間ディレクトリのシンボリックリンク経由（PR #1 レビュー指摘） ---------------------


def _stale_volume_via_link(tmp_path: Path) -> tuple[Path, Path]:
    """~/ssd -> /Volumes/SSD で、SSD が外れて空ディレクトリだけ残った状態を再現する。"""
    fake_volumes = tmp_path / "Volumes"
    (fake_volumes / "SSD" / "Music").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    (home / "ssd").symlink_to(fake_volumes / "SSD", target_is_directory=True)
    return home / "ssd" / "Music", fake_volumes


def test_stale_volume_reached_via_intermediate_symlink_is_rejected(tmp_path: Path) -> None:
    root, fake_volumes = _stale_volume_via_link(tmp_path)
    r = check_root(root, volumes_dir=fake_volumes)
    assert not r.ok
    assert any("not mounted" in p for p in r.problems)
    assert r.mount_point == (fake_volumes / "SSD").resolve()


def test_returned_root_is_resolved_location(library: Path, tmp_path: Path) -> None:
    # 中間リンクは許可するが、walker には検査済みの実パスを渡す
    (tmp_path / "alias").symlink_to(library.parent, target_is_directory=True)
    r = check_root(tmp_path / "alias" / library.name)
    assert r.ok
    assert r.root == library.resolve()


def test_root_symlink_is_still_rejected_even_if_target_is_mounted(tmp_path: Path) -> None:
    # 解決後の実体が正常でも、ルート自体がリンクなら明示的に拒否する方針は維持する
    link = tmp_path / "root-link"
    link.symlink_to(Path("/"), target_is_directory=True)
    r = check_root(link, volumes_dir=Path("/"), require_mount=False)
    assert not r.ok
    assert any("symlink" in p for p in r.problems)


# ---- ルート実体の記録（walker・終了時チェックでの照合用） ---------------------------


def test_identity_is_recorded_for_valid_root(library: Path) -> None:
    st = library.stat()
    assert check_root(library).identity == DirIdentity(st.st_dev, st.st_ino)


def test_identity_is_none_when_preflight_fails(tmp_path: Path) -> None:
    assert check_root(tmp_path / "missing").identity is None


# ---- 確認の途中でボリュームが消える（PR #1 Copilot 指摘 #2） ------------------------


def test_volume_vanishing_mid_preflight_is_reported_not_raised(
    vanishing_volume: tuple[Path, Path],
) -> None:
    volumes, root = vanishing_volume
    r = check_root(root, volumes_dir=volumes)

    assert not r.ok
    assert r.identity is None
    assert any(p.startswith("root inspection failed") for p in r.problems)
