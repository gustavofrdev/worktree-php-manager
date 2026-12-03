"""--plan: o que new, adopt e rm fariam, sem tocar em nada, para o usuário aprovar antes."""

import shlex
from dataclasses import asdict, dataclass, field
from typing import Any

from wtp.actions.provision import NewOptions
from wtp.actions.services import Services
from wtp.adapters.fpm import php_socket
from wtp.core.errors import WtpError
from wtp.core.manifest import Manifest
from wtp.core.naming import WorktreeTarget
from wtp.core.validation import ensure_db_name, validate_branch

# Valem para qualquer worktree; o agente repassa ao usuário junto com o plano.
ALWAYS = (
    "Nunca use git stash: ele é compartilhado entre todos os worktrees do repositório.",
    "Cada worktree tem cookie de sessão próprio: é preciso fazer login de novo nele.",
    "Um host sem vhost próprio cai em outro site sem dar erro; quem prova que a URL é "
    "deste worktree é o wtp doctor, não um HTTP 200.",
)


@dataclass
class Plan:
    """O que vai acontecer, em texto para o usuário ler antes de aprovar."""

    action: str
    project: str
    name: str
    path: str
    url: str
    branch: str = ""
    vhost_file: str = ""
    database: str = ""
    steps: list[str] = field(default_factory=list)
    cautions: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    command: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Plano pronto para o --json.

        Exemplo:
            json.dumps(plan.as_dict())
        """
        return {"plan": True, **asdict(self)}


class NewPlanner:
    """Monta o plano do wtp new (ou adopt) com as mesmas regras da execução real.

    Exemplo:
        NewPlanner(services, target, NewOptions(branch="feat/x")).plan().steps
    """

    def __init__(self, services: Services, target: WorktreeTarget, options: NewOptions) -> None:
        self.services = services
        self.target = target
        self.options = options
        self.project = target.project
        self.git = services.git(target.project)
        self.manifest = services.manifests.load(target.slug)

    def plan(self) -> Plan:
        """Devolve o plano; bloqueios vão em blockers em vez de virar exceção.

        Exemplo:
            planner.plan().blockers  # [] quando dá para executar
        """
        target = self.target
        plan = Plan(
            "adopt" if self.options.adopt else "new",
            self.project.key,
            target.name,
            str(target.path),
            target.url,
            command=self._command(),
        )
        plan.vhost_file = str(self.services.apache.conf_file(target.vhost_name))
        self._check_blockers(plan)
        plan.branch = self._branch_line(plan)
        plan.database = self._database_line()
        plan.steps = self._steps()
        plan.cautions = self._cautions(plan)
        return plan

    def _command(self) -> str:
        options = self.options
        args = ["wtp", "adopt" if options.adopt else "new", self.project.key, self.target.name]
        pairs = [("--branch", options.branch), ("--from", options.base), ("--db", options.db)]
        args += [part for flag, value in pairs if value for part in (flag, value)]
        args += [] if options.run_composer else ["--no-composer"]
        return shlex.join([*args, "--yes", "--json"])

    def _check_blockers(self, plan: Plan) -> None:
        try:
            self._validate()
        except WtpError as error:
            plan.blockers.append(f"{error.message} {error.hint}".strip())
            return
        path, managed = self.target.path, self.manifest is not None
        is_worktree = self.git.is_worktree(path)
        if path.exists() and not is_worktree:
            plan.blockers.append(f"{path} já existe e não é worktree deste repositório.")
        elif is_worktree and not (managed or self.options.adopt):
            plan.blockers.append(
                f"Já existe um worktree em {path} que o wtp não criou. Para servir esse "
                f"mesmo: wtp adopt {self.project.key} {self.target.name}"
            )
        elif self.options.adopt and not is_worktree:
            plan.blockers.append(f"Não há worktree em {path} para adotar; use wtp new.")
        self._check_vhost_owner(plan)

    def _validate(self) -> None:
        for branch in (self.options.branch, self.options.base):
            if branch:
                validate_branch(branch)
        if self.options.db:
            ensure_db_name(self.options.db)
        if not (self.project.main_checkout / ".git").exists():
            raise WtpError(f"Checkout principal {self.project.main_checkout} não é git.")

    def _check_vhost_owner(self, plan: Plan) -> None:
        name = self.target.vhost_name
        apache = self.services.apache
        if apache.exists(name) and not apache.is_ours(name):
            plan.blockers.append(
                f"{apache.conf_file(name)} existe e não é do wtp; escolha outro nome."
            )

    def _branch_line(self, plan: Plan) -> str:
        if self.git.is_worktree(self.target.path):
            branch = self.git.current_branch(self.target.path)
            return f"{branch} (o worktree já existe; o wtp só completa o que faltar)"
        branch = self.options.branch or self.target.default_branch
        if self.git.has_local_branch(branch):
            return f"{branch} (branch local existente, sem criar outra)"
        base = f"origin/{self.options.base or self.project.main_branch}"
        return f"{branch} (nova, a partir de {base}, depois de um git fetch)"

    def _database_line(self) -> str:
        key = self.project.db_override_key
        if self.options.db and key:
            return f"isolado: {key} = {self.options.db} no .env do worktree"
        return "compartilhado com o checkout principal e com todos os outros worktrees"

    def _steps(self) -> list[str]:
        steps = self._worktree_steps() + self._env_steps() + self._file_steps()
        steps += self._composer_steps()
        name = self.target.vhost_name
        steps.append(
            f"Com sudo: criar {self.services.apache.conf_file(name)} (ServerName "
            f"{self.target.host}, PHP {self.project.php_version} em "
            f"{php_socket(self.project.php_version)}), a2ensite, apache2ctl configtest e "
            "systemctl reload apache2. Se o configtest falhar, desfaz e não recarrega."
        )
        return steps

    def _worktree_steps(self) -> list[str]:
        if self.git.is_worktree(self.target.path):
            return []
        return [f"git fetch origin e git worktree add em {self.target.path}."]

    def _env_steps(self) -> list[str]:
        env = self.target.path / self.project.env_file
        source = self.project.main_checkout / self.project.env_file
        key = self.project.base_url_key
        url = f"{key} = {self.target.url}" if key else "sem mexer na URL (base_url_key vazio)"
        return [f"Criar {env} copiando {source}, com {url}."]

    def _file_steps(self) -> list[str]:
        root = self.target.path
        copies = [f for f in self.project.copy_files if not (root / f).exists()]
        dirs = [d for d in self.project.ensure_dirs if not (root / d).is_dir()]
        steps = [f"Copiar do checkout principal: {', '.join(copies)}."] if copies else []
        steps += [f"Criar pastas: {', '.join(dirs)}."] if dirs else []
        writable = ", ".join(self.project.writable_dirs)
        steps.append(f"Conferir se o usuário do PHP-FPM grava em {writable} (sudo só se precisar).")
        return steps

    def _composer_steps(self) -> list[str]:
        vendor_ready = (self.target.path / "vendor").exists() or self.git.is_tracked(
            "vendor/autoload.php"
        )
        has_composer = (self.project.main_checkout / "composer.json").exists()
        if vendor_ready or not has_composer or not self.options.run_composer:
            return []
        return [f"composer install com PHP {self.project.php_version} (vendor/ não é versionado)."]

    def _cautions(self, plan: Plan) -> list[str]:
        cautions = list(ALWAYS)
        if not self.options.db:
            cautions.insert(
                0,
                "O banco é compartilhado: uma migration rodada neste worktree "
                "muda o esquema para o checkout principal e todos os outros.",
            )
        cautions += self._migration_cautions(plan)
        if not self.project.base_url_key:
            cautions.append(
                "O wtp não sabe a chave da URL base deste projeto; a URL não será ajustada."
            )
        return cautions

    def _migration_cautions(self, plan: Plan) -> list[str]:
        base = f"origin/{self.project.main_branch}"
        subdir = self.project.migrations_dir
        if self.git.is_worktree(self.target.path):
            added = self.git.files_added_since(self.target.path, base, subdir)
        else:
            branch = self.options.branch or self.target.default_branch
            added = (
                self.git.files_added_between(base, branch, subdir)
                if self.git.has_local_branch(branch)
                else []
            )
        if not added:
            return []
        return [
            f"A branch traz {len(added)} migration(s) que {base} não tem: {', '.join(added[:5])}."
        ]


class RmPlanner:
    """Monta o plano do wtp rm a partir do manifesto, sem remover nada.

    Exemplo:
        RmPlanner(services, target, delete_branch=True).plan().steps
    """

    def __init__(self, services: Services, target: WorktreeTarget, delete_branch: bool) -> None:
        self.services = services
        self.target = target
        self.delete_branch = delete_branch
        self.git = services.git(target.project)

    def plan(self) -> Plan:
        """Devolve o que o rm removeria e o que impediria o rm.

        Exemplo:
            planner.plan().blockers  # ['... alterações não commitadas ...']
        """
        target = self.target
        flags = ["--delete-branch"] if self.delete_branch else []
        command = shlex.join(
            ["wtp", "rm", target.project.key, target.name, *flags, "--yes", "--json"]
        )
        plan = Plan(
            "rm", target.project.key, target.name, str(target.path), target.url, command=command
        )
        manifest = self.services.manifests.load(target.slug)
        if manifest is None:
            plan.blockers.append(f"O wtp não tem registro de {target.slug}. Veja wtp ls.")
            return plan
        plan.branch = manifest.branch
        plan.vhost_file = str(self.services.apache.conf_file(target.vhost_name))
        plan.steps = self._steps(manifest)
        plan.blockers = self._dirty_blockers(manifest)
        return plan

    def _steps(self, manifest: Manifest) -> list[str]:
        # Mesmas condições do Teardown: o plano não pode prometer o que o rm vai pular.
        return [*self._vhost_steps(), self._files_step(manifest), *self._branch_steps(manifest)]

    def _vhost_steps(self) -> list[str]:
        conf = self.services.apache.conf_file(self.target.vhost_name)
        if not conf.exists():
            return [f"Vhost {conf} não existe mais: nada para tirar do Apache (sem sudo)."]
        return [f"Com sudo: a2dissite e apagar {conf}, apache2ctl configtest e reload do Apache."]

    def _files_step(self, manifest: Manifest) -> str:
        path = self.target.path
        if manifest.created_worktree and self.git.is_worktree(path):
            return f"git worktree remove {path} (pasta inteira)."
        if manifest.created_worktree:
            return f"A pasta {path} não existe mais: git worktree prune e apagar o registro do wtp."
        extra = [self.target.project.env_file, *manifest.copied_files, *manifest.created_dirs]
        return f"Worktree adotado: fica no lugar; saem só {', '.join(extra)}."

    def _branch_steps(self, manifest: Manifest) -> list[str]:
        if not self.delete_branch:
            return [f"A branch {manifest.branch} fica."]
        if not manifest.created_branch:
            return [f"A branch {manifest.branch} fica: não foi criada pelo wtp."]
        base = manifest.base_ref or f"origin/{self.target.project.main_branch}"
        return [
            f"Apagar a branch {manifest.branch} só se todos os commits dela já estiverem em {base}."
        ]

    def _dirty_blockers(self, manifest: Manifest) -> list[str]:
        path = self.target.path
        if not manifest.created_worktree or not self.git.is_worktree(path):
            return []
        dirty = self.git.dirty_files(path)
        if not dirty:
            return []
        return [f"{path} tem alterações não commitadas: {', '.join(d.strip() for d in dirty[:5])}."]


def plan_new(services: Services, target: WorktreeTarget, options: NewOptions) -> Plan:
    """Atalho para NewPlanner(...).plan().

    Exemplo:
        plan_new(services, target, NewOptions(branch="feat/x")).command
    """
    return NewPlanner(services, target, options).plan()


def plan_rm(services: Services, target: WorktreeTarget, delete_branch: bool) -> Plan:
    """Atalho para RmPlanner(...).plan().

    Exemplo:
        plan_rm(services, target, delete_branch=True).steps
    """
    return RmPlanner(services, target, delete_branch).plan()


def format_plan(plan: Plan) -> str:
    """Texto do plano para mostrar ao usuário antes de pedir o OK.

    Exemplo:
        print(format_plan(plan_new(services, target, NewOptions())))
    """
    fields = [
        ("Ação", plan.action),
        ("Pasta", plan.path),
        ("URL", plan.url),
        ("Branch", plan.branch),
        ("Vhost", plan.vhost_file),
        ("Banco", plan.database),
    ]
    lines = ["Plano (nada foi feito ainda)", *(f"  {k}: {v}" for k, v in fields if v)]
    lines += _section("Passos", [f"{i}. {s}" for i, s in enumerate(plan.steps, 1)])
    lines += _section("Cuidados", [f"- {c}" for c in plan.cautions])
    lines += _section("Bloqueios", [f"- {b}" for b in plan.blockers])
    lines += ["", f"Para executar depois do OK: {plan.command}"]
    return "\n".join(lines)


def _section(title: str, items: list[str]) -> list[str]:
    return ["", f"{title}:", *(f"  {item}" for item in items)] if items else []
