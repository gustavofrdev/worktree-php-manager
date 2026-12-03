from pathlib import Path

from tests.fakes import Sandbox, make_sandbox
from wtp.actions.plan import format_plan, plan_new, plan_rm
from wtp.actions.provision import NewOptions, provision

SIDE_EFFECTS = (("fetch",), ("worktree", "add"), ("sudo",), ("worktree", "remove"), ("update-ref",))


def _no_side_effects(box: Sandbox) -> bool:
    return all(box.runner.count(*needle) == 0 for needle in SIDE_EFFECTS)


def test_new_plan_describes_everything_and_touches_nothing(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    plan = plan_new(
        box.services,
        box.services.target("outserv_agenda", "fix-login"),
        NewOptions(branch="feat/fix-login"),
    )
    assert plan.path == str(tmp_path / "Projects" / "outserv_agenda-fix-login")
    assert plan.url == "http://fix-login.agenda.localhost/"
    assert "feat/fix-login" in plan.branch and "origin/main" in plan.branch
    assert plan.vhost_file.endswith("wtp-outserv_agenda-fix-login.conf")
    assert any("sudo" in step for step in plan.steps)
    assert any("banco é compartilhado" in caution for caution in plan.cautions)
    assert plan.command == "wtp new outserv_agenda fix-login --branch feat/fix-login --yes --json"
    assert plan.blockers == []
    assert _no_side_effects(box)
    assert not Path(plan.path).exists()
    assert box.services.manifests.load("outserv_agenda-fix-login") is None


def test_new_plan_with_existing_branch_warns_about_its_migrations(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    box.git.branches.add("feat/x")
    box.runner.reply("--diff-filter=A", stdout="app/Database/Migrations/2026_x.php\n")
    plan = plan_new(
        box.services, box.services.target("outserv_agenda", "x"), NewOptions(branch="feat/x")
    )
    assert "branch local existente" in plan.branch
    assert any("2026_x.php" in caution for caution in plan.cautions)


def test_new_plan_with_db_is_isolated(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    plan = plan_new(
        box.services, box.services.target("outserv_agenda", "x"), NewOptions(db="AGENDA_X")
    )
    assert "database.dbportal.database = AGENDA_X" in plan.database
    assert not any("banco é compartilhado" in caution for caution in plan.cautions)
    assert "--db AGENDA_X" in plan.command


def test_new_plan_blocks_on_unmanaged_worktree(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    path = tmp_path / "Projects" / "outserv_agenda-hotfix"
    path.mkdir()
    box.git.worktrees[path] = "hotfix/select2"
    plan = plan_new(box.services, box.services.target("outserv_agenda", "hotfix"), NewOptions())
    assert "wtp adopt outserv_agenda hotfix" in plan.blockers[0]


def test_new_plan_for_existing_wtp_worktree_says_it_only_completes(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    target = box.services.target("outserv_agenda", "hotfix")
    provision(box.services, target, NewOptions())
    plan = plan_new(box.services, target, NewOptions())
    assert "já existe" in plan.branch


def test_rm_plan_lists_removals_without_removing(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    target = box.services.target("outserv_agenda", "hotfix")
    provision(box.services, target, NewOptions())
    plan = plan_rm(box.services, target, delete_branch=True)
    joined = " ".join(plan.steps)
    assert "wtp-outserv_agenda-hotfix" in joined and "worktree" in joined and "wtp/hotfix" in joined
    assert plan.command == "wtp rm outserv_agenda hotfix --delete-branch --yes --json"
    assert Path(plan.path).exists()
    assert box.services.apache.exists("wtp-outserv_agenda-hotfix")


def test_rm_plan_blocks_on_dirty_worktree(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    target = box.services.target("outserv_agenda", "hotfix")
    provision(box.services, target, NewOptions())
    box.git.dirty[target.path] = [" M app/x.php"]
    assert "não commitadas" in plan_rm(box.services, target, delete_branch=False).blockers[0]


def test_format_plan_is_readable_for_the_user(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    text = format_plan(
        plan_new(box.services, box.services.target("outserv_agenda", "x"), NewOptions())
    )
    assert text.startswith("Plano (nada foi feito ainda)")
    for label in ("Pasta:", "URL:", "Branch:", "Vhost:", "Banco:", "Passos:", "Cuidados:"):
        assert label in text


def _orphan(box: Sandbox, name: str) -> Path:
    # Pasta apagada à mão e vhost já fora do Apache: só sobrou o manifesto.
    target = box.services.target("outserv_agenda", name)
    provision(box.services, target, NewOptions())
    box.runner.run(["git", "worktree", "remove", str(target.path)])
    box.services.apache.conf_file(target.vhost_name).unlink()
    (box.services.apache.paths.sites_enabled / f"{target.vhost_name}.conf").unlink()
    return target.path


def test_rm_plan_for_orphan_record_matches_what_rm_does(tmp_path: Path) -> None:
    box = make_sandbox(tmp_path)
    _orphan(box, "sumiu")
    plan = plan_rm(box.services, box.services.target("outserv_agenda", "sumiu"), False)
    joined = " ".join(plan.steps)
    assert "Com sudo" not in joined and "a2dissite" not in joined
    assert "git worktree remove" not in joined
    assert "não existe mais" in joined and "registro" in joined
    assert plan.blockers == []
