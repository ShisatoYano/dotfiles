"""Tests for ask-irreversible-commands.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Expected verdicts come from the hook's docstring, not from its code. The
hook is started as a subprocess, as Claude Code does: exit code 2 blocks,
permissionDecision "ask" on stdout prompts, exit 0 with empty stdout passes.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import tempfile
import unittest

from .hook_runner import bash, hook_path, run_hook, run_hook_process

HOOK = hook_path("ask-irreversible-commands.py", "ASK_IRREVERSIBLE_COMMANDS_HOOK")
SCRATCH = f"/tmp/claude-{os.getuid()}"

# Writes that went through without a prompt before this hook. (why, command)
ASKED = [
    ("pr close", "gh pr close 1"),
    ("pr reopen", "gh pr reopen 1"),
    ("pr edit", "gh pr edit 1 --title x"),
    ("issue create", "gh issue create --title x --body y"),
    ("issue comment", "gh issue comment 1 --body x"),
    ("issue close", "gh issue close 1"),
    ("issue edit", "gh issue edit 1 --title x"),
    ("issue delete", "gh issue delete 1"),
    ("label delete", "gh label delete bug"),
    ("release create", "gh release create v1"),
    ("release delete", "gh release delete v1"),
    ("repo edit", "gh repo edit o/r --description x"),
    ("repo create", "gh repo create o/new --private"),
    ("api DELETE", "gh api -X DELETE repos/o/r/git/refs/heads/x"),
    ("api PATCH", "gh api -X PATCH repos/o/r -f description=x"),
    ("api PUT", "gh api -X PUT repos/o/r/topics -f names[]=x"),
    ("api POST", "gh api -X POST repos/o/r/labels -f name=x"),
    ("api graphql mutation", "gh api graphql -f query='mutation{addStar(input:{starrableId:\"x\"}){clientMutationId}}'"),
    ("workflow run", "gh workflow run ci.yml"),
    ("run cancel", "gh run cancel 1"),
    ("gist create", "gh gist create f.txt"),
    ("secret set", "gh secret set X --body y"),
    ("secret delete", "gh secret delete X"),
    ("variable set", "gh variable set X --body y"),
    ("variable delete", "gh variable delete X"),
    ("cache delete", "gh cache delete --all"),
    ("rm -r outside the scratchpad", "rm -r /home/user/x"),
    ("rm -rf outside the scratchpad", "rm -rf /home/user/x"),
    ("branch -D", "git branch -D foo"),
    ("tag -d", "git tag -d v1"),
    # The ways the list is read.
    ("api POST implied by a field", "gh api repos/o/r/labels -f name=x"),
    ("api POST implied by --input", "gh api repos/o/r/labels --input body.json"),
    ("api method inside a group of short flags", "gh api -iXDELETE repos/o/r/git/refs/heads/x"),
    ("api method from a variable", 'gh api -X "$M" repos/o/r'),
    ("api flags from word splitting", "gh api repos/o/r $FLAGS"),
    ("api endpoint that may be a flag", 'gh api "$EP"'),
    ("graphql query from a file", "gh api graphql -F query=@q.graphql"),
    ("graphql query from a substitution", 'gh api graphql -f query="$(cat q.graphql)"'),
    ("graphql --input", "gh api graphql --input q.json"),
    ("a subcommand gh doesn't have yet", "gh newthing do"),
    ("an extension or alias", "gh my-alias 1"),
    ("action from a variable", "gh issue $ACTION 1"),
    ("group from a variable", "gh $GROUP close 1"),
    ("--repo value that may split before the action", "gh -R $R issue list"),
    ("browse", "gh browse"),
    ("gh named by a variable", "G=gh; $G issue close 1"),
    ("gh in sh -c", "sh -c 'gh issue close 1'"),
    ("rm -R", "rm -R /home/user/x"),
    ("rm --recursive", "rm --recursive /home/user/x"),
    ("rm -fr", "rm -fr /home/user/x"),
    ("rm -r after its target", "rm /home/user/x -r"),
    ("rm -r of the scratchpad's root", f"rm -r {SCRATCH}"),
    ("rm -r with .. out of the scratchpad", f"rm -r {SCRATCH}/../etc"),
    ("rm -r with one target outside", f"rm -r {SCRATCH}/s/x /home/user/x"),
    ("rm -r of ~", "rm -rf ~/x"),
    ("rm -r with targets from xargs", "find . -name x | xargs rm -rf"),
    ("rm -r run by find -exec ;", "find /home/user -name x -exec rm -rf {} \\;"),
    ("rm -r run by find -exec +", "find /home/user -name x -exec rm -rf {} +"),
    ("rm -r run by find -execdir", "find /home/user -execdir rm -rf {} +"),
    ("rm -r run by find -ok", "find /home/user -ok rm -rf {} \\;"),
    ("rm -r run by the second -exec", "find /home/user -name x -exec ls {} \\; -exec rm -rf {} +"),
    ("rm -r run by find -exec through a wrapper", "find /home/user -name x -exec sudo rm -rf {} +"),
    ("rm -r run by an -exec after a test's -exec value", "find /home/user -name -exec -exec rm -rf {} +"),
    ("rm -r run by an -exec after a test's -ok value", "find /home/user -path -ok -exec rm -rf {} +"),
    ("heredoc to a find -exec with no end", "find . -exec cat <<'EOF'\nrm -rf /home/user/x\nEOF"),
    ("rm -r of an absolute path with .. after cd", f"cd /home/user && rm -r {SCRATCH}/s/../../../home/user/x"),
    ("branch -d --force", "git branch -d --force foo"),
    ("branch --delete --force", "git branch --delete --force foo"),
    ("branch -df", "git branch -df foo"),
    ("branch -D after git -C", "git -C repo branch -D foo"),
    ("tag --delete", "git tag --delete v1"),
    # A flag cobra doesn't know takes the next word as its value, so the subcommand comes after it.
    ("unknown flag before the group eats search", "gh --comment search issue close 1"),
    ("unknown flag before the group eats search, pr", "gh --title search pr edit 1"),
    ("unknown short flag before the group eats status", "gh -t status issue create -b x"),
    ("unknown flag before the group eats help", "gh --body help issue comment 1"),
    ("unknown flag before api eats version", "gh --template version api -X DELETE repos/o/r/git/refs/heads/x"),
    ("unknown flag between group and action eats view", "gh pr --title view edit 1"),
    ("unknown flag between group and action eats list", "gh issue --comment list close 1"),
    ("unknown flag between group and action eats get", "gh config --host get set editor nano"),
    # GNU rm and git's parse-options take a long option cut to a prefix only it has.
    ("rm --rec", "rm --rec /home/yano/x"),
    ("rm --recur -f", "rm --recur -f /home/yano/x"),
    ("branch --del --forc", "git branch --del --forc b1"),
    ("branch --delete --forc", "git branch --delete --forc b1"),
    ("branch --del -f", "git branch --del -f b1"),
    ("tag --del", "git tag --del v1"),
    ("tag --dele", "git tag --dele v1"),
    # Only the real graphql endpoint is read as GraphQL.
    ("api DELETE of a ref named graphql", "gh api -X DELETE repos/o/r/git/refs/heads/graphql"),
    ("api PATCH of a ref named graphql", "gh api -X PATCH repos/o/r/git/refs/heads/graphql -f sha=abc -F force=true"),
    ("api DELETE of a label named graphql", "gh api -X DELETE repos/o/r/labels/graphql"),
    # A command name built from an expansion.
    ("rm named by a variable", "$RM -rf /x"),
    ("rm named by an assigned variable", "X=rm; $X -rf /home/yano/x"),
    ("rm named by a variable asks where rm is blocked", "$RM -rf $D"),
    ("git named by a variable", "$GIT branch -D x"),
    ("git named by an assigned variable", "G=git; $G branch -D x"),
    ("git subcommand from a variable with -D", "git $SUB -D x"),
    ("git subcommand that word splitting may build", "git $SUB x"),
    ("label clone overwrites this repo's labels", "gh label clone other/repo --force"),
]

BLOCKED = [
    ("repo delete", "gh repo delete o/r --yes"),
    # rm whose targets can't be read, wherever they lead.
    ("rm -r of a variable", 'rm -r "$D"'),
    ("rm -r of a variable assigned again", f"D={SCRATCH}/s/x; D=/home/yano; rm -rf $D"),
    ("rm -r of a substitution", "T=$(mktemp -d); rm -rf $T"),
    ("rm -r of a glob", f"rm -r {SCRATCH}/s/*"),
    ("rm -r of braces", f"rm -r {SCRATCH}/s/{{a,b}}"),
    ("rm flags from a variable", "rm $FLAGS /home/user/x"),
    ("rm whose first word may be -r", 'rm "$A" /home/user/x'),
    ("rm -r relative after cd", "cd /home/user && rm -r x"),
    ("rm -r relative after a cd that may fail before ;", f"cd {SCRATCH}/s/x; rm -rf y"),
    ("rm -r with .. after cd", f"cd {SCRATCH}/s && rm -rf ../../../home/x"),
    ("rm -r relative after pushd", f"pushd {SCRATCH}/s && rm -rf y"),
    ("rm -r of {} after cd", "cd /home/user && rm -rf {}"),
    ("rm -r of a word with {} after cd", "cd /home/user && rm -rf x{}"),
    ("rm -r of {} from xargs -I after cd", "cd /home/user && ls | xargs -I{} rm -rf {}"),
    ("rm -r of a word with {} after pushd", "pushd /home/user && rm -r a{}b"),
    ("rm -r run by find -exec after cd", f"cd {SCRATCH}/s && find . -exec rm -rf {{}} +"),
    ("rm -r of a target outside and a glob", f"rm -rf /home/user/x {SCRATCH}/s/*"),
    ("rm -r through a link ln makes first", f"ln -s /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/"),
    ("rm -r under a link ln makes first", f"ln -s /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/sub"),
    ("rm -r of a link ln makes first", f"ln -s /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L"),
    ("rm -r after ln -sfn and ;", f"ln -sfn /home/user {SCRATCH}/s/L; rm -rf {SCRATCH}/s/L/x"),
    ("rm -r through a link cp -s makes", f"cp -s /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/"),
    ("rm -r through a link cp -as makes", f"cp -as /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/"),
    ("rm -r through a link cp --symbolic-link makes", f"cp --symbolic-link /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/"),
    ("rm -r through a link cp --sy makes", f"cp --sy /home/user/x {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/"),
    ("rm -r before ln in a loop", f"for i in 1 2; do rm -rf {SCRATCH}/s/L/x; ln -sfn /home/user {SCRATCH}/s/L; done"),
]

# Reads, and the writes left to the other hooks. (why, command)
PASSED = [
    ("pr view", "gh pr view 1"),
    ("pr diff", "gh pr diff 1"),
    ("api GET", "gh api repos/x/y/pulls/1/comments"),
    ("graphql query", "gh api graphql -f query='query{viewer{login}}'"),
    ("search", "gh search prs x"),
    ("branch -d", "git branch -d foo"),
    ("rm -r in the scratchpad", f"rm -r {SCRATCH}/s/x/y"),
    ("rm -f, not recursive", "rm -f file"),
    ("pr list", "gh pr list --state open"),
    ("pr checks", "gh pr checks 1 --watch"),
    ("pr status", "gh pr status"),
    ("pr checkout", "gh pr checkout 1"),
    ("issue view", "gh issue view 1 --repo o/r --comments"),
    ("issue list", "gh issue list --repo o/r --assignee @me"),
    ("run view", "gh run view 1 --log"),
    ("run watch", "gh run watch 1"),
    ("release download", "gh release download v1"),
    ("repo view", "gh repo view o/r --json deleteBranchOnMerge"),
    ("repo clone", "gh repo clone o/r"),
    ("workflow list", "gh workflow list"),
    ("label list", "gh label list"),
    ("auth status", "gh auth status"),
    ("status", "gh status"),
    ("version", "gh --version"),
    ("a group alone prints help", "gh issue"),
    ("--repo before the group", "gh -R o/r pr view 1"),
    ("a variable after the action", 'gh pr view "$N"'),
    ("an unquoted variable after the action", "gh pr view $N"),
    ("api GET with -X GET and fields", "gh api -X GET search/issues -f q=x"),
    ("api GET with a quoted variable in the endpoint", 'gh api "repos/$R/pulls/1/comments"'),
    ("api with --jq", "gh api repos/o/r/pulls/1/commits --jq '.[].sha'"),
    ("api diff header", "gh api -H 'Accept: application/vnd.github.diff' repos/o/r/compare/a...b"),
    ("graphql query with variables", "gh api graphql -F owner=o -f query='query($owner:String!){repositoryOwner(login:$owner){id}}'"),
    ("pr create, judged by ask-pr-evidence.py", "gh pr create --draft --body-file b.md"),
    ("pr ready, judged by block-pr-write-actions.py", "gh pr ready 1"),
    ("pr merge, judged by block-pr-write-actions.py", "gh pr merge 1 --match-head-commit abc1234"),
    ("gh only in a commit message", "git commit -m 'gh issue close 1; rm -rf /'"),
    ("rm -rf with -- in the scratchpad", f"rm -rf -- {SCRATCH}/s/x"),
    ("rm -r of several scratchpad paths", f"rm -r {SCRATCH}/s/x {SCRATCH}/s/y"),
    ("rm of a variable after --", 'rm -f -- "$F"'),
    ("branch listing", "git branch -a"),
    ("branch -m", "git branch -m old new"),
    ("tag listing", "git tag -l"),
    ("tag -m whose message starts with d", "git tag -a v1 -md"),
    ("not gh, rm or git", "ls -la"),
    ("--repo before the group", "gh --repo o/r issue list"),
    ("--repo= before the group", "gh --repo=o/r issue list"),
    ("--help before the group", "gh --help"),
    ("graphql query to the full URL", "gh api https://api.github.com/graphql -f query='query{viewer{login}}'"),
    ("branch --list", "git branch --list"),
    ("tag --list", "git tag --list"),
    ("branch --d with an ambiguous --fo, which git refuses", "git branch --d --fo b1"),
    ("rm --verbose, not recursive", "rm --verbose file"),
    ("gist clone copies to this machine", "gh gist clone abc"),
    ("a variable command without rm or git flags", '$EDITOR "$F"'),
    ("git subcommand from a quoted variable without -d/-D", 'git "$SUB" --stat'),
    ("[ is a command, not a glob", "[ -f $R/x ] && echo y"),
    ("find -exec grep", "find . -name '*.py' -exec grep -l foo {} +"),
    ("find -exec cat", "find . -exec cat {} \\;"),
    ("find -exec ls", "find . -exec ls -l {} +"),
    ("-exec as another command's argument", "echo -exec rm -rf /home/user/x"),
    ("[ with substitutions", '[ "$(gh pr view 1 --json headRefOid)" = "$(git rev-parse HEAD)" ]'),
    ("cp without -s, then rm -r in the scratchpad", f"cp -a /home/user/x {SCRATCH}/s/y && rm -rf {SCRATCH}/s/y"),
    ("cp -t whose value has an s, then rm -r", f"cp -t{SCRATCH}/s /home/user/x && rm -rf {SCRATCH}/s/y"),
    ("ln, then rm without -r", f"ln -s /home/user/x {SCRATCH}/s/L && rm -f {SCRATCH}/s/L"),
    ("rm of a file outside the scratchpad", "rm /home/user/x"),
    ("find without -delete", "find /home/user -name x -print"),
    ("find whose -name value is -exec", "find /home/user -name -exec"),
    ("truncate --help", "truncate --help"),
    ("truncate --version", "truncate --version"),
    ("shred --version", "shred --version"),
    ("shred --help before a file", "shred --help /home/user/x"),
    ("command -v shred", "command -v shred truncate"),
    ("truncate as grep's pattern", "grep -rn truncate /home/user"),
    ("deletions only in a commit message", "git commit -m 'find / -delete; truncate -s 0 a; shred b'"),
    ("deletions only in a heredoc to cat", "cat <<'EOF'\nfind /home -delete\nshred /home/x\nEOF"),
]


# Deletions other than rm: asked when a target is outside the scratchpad, passed
# when every one is under it. {d} is the folder deleted from. (why, command)
DELETIONS = [
    ("find -delete", "find {d} -name x -delete"),
    ("find -delete after -P", "find -P {d} -delete"),
    ("find with a second starting point", "find {s}/ok {d} -delete"),
    ("find -delete through env", "env find {d} -delete"),
    ("find -delete in sh -c", "sh -c 'find {d} -delete'"),
    ("find -delete run by find -exec", "find . -maxdepth 0 -exec find {d} -delete \\;"),
    # The find of Claude Code's shell is bfs: paths may follow the expression, -rm deletes.
    ("bfs: path after the expression", "find -name x {d} -delete"),
    ("bfs: -f path", "find -f {d} -delete"),
    ("bfs: -rm", "find {d} -name x -rm"),
    ("truncate -s 0", "truncate -s 0 {d}/f"),
    ("truncate -s0 attached", "truncate -s0 {d}/f"),
    ("truncate --size=0", "truncate --size=0 {d}/f"),
    ("truncate -cs 0", "truncate -cs 0 {d}/f"),
    ("truncate with options after the file", "truncate {d}/f -s 0"),
    ("truncate with a second file", "truncate -s 0 {s}/ok {d}/f"),
    ("truncate after --", "truncate -s 0 -- {d}/f"),
    ("shred", "shred {d}/f"),
    ("shred -u with -n", "shred -u -n 3 {d}/f"),
    ("shred --iterations 3", "shred --iterations 3 --remove {d}/f"),
]

# Deletions whose targets can't be read, so they ask wherever they lead. (why, command)
DELETIONS_UNREAD = [
    ("find -delete from a variable", 'find "$D" -delete'),
    ("find -delete from a glob", f"find {SCRATCH}/s/* -delete"),
    ("find -delete from a list", f"find -files0-from {SCRATCH}/s/list -delete"),
    ("find -delete following links", f"find -L {SCRATCH}/s -delete"),
    ("find -delete with -follow", f"find {SCRATCH}/s -follow -delete"),
    ("find -delete run by find -exec", f"find {SCRATCH}/s -exec find {{}} -delete \\;"),
    ("find -delete with -L grouped with another flag", "find -EL . -delete"),
    ("find -delete with an unquoted glob that may add paths", f"find {SCRATCH}/s/d ! -name *.log -delete"),
    ("find -delete with braces in a name", f"find {SCRATCH}/s/d ! -name {{a.log,b.log}} -delete"),
    ("find -delete with braces that add a path", f"find {SCRATCH}/s/d ! -name {{a,/home/user}} -delete"),
    ("find -delete with paths from xargs", "cat list | xargs -I% find % -delete"),
    ("truncate of a variable", 'truncate -s 0 "$F"'),
    ("truncate whose size may split into files", f"truncate -s $N {SCRATCH}/s/f"),
    ("truncate with files from xargs", "cat list | xargs truncate -s 0"),
    ("shred with files from xargs", "cat list | xargs shred"),
    ("truncate with files from xargs after a named one", f"cat list | xargs truncate -s 0 {SCRATCH}/s/ok"),
    ("shred of what xargs -I fills in", "cat list | xargs -I% shred -u %"),
    ("shred in sh -c run by xargs", "cat list | xargs -I% sh -c 'shred %'"),
    # xargs behind a wrapper the hook doesn't know, or named by a variable path.
    ("shred by xargs under flock", f"cat list | flock {SCRATCH}/s/k xargs shred -u"),
    ("shred by xargs under taskset", "cat list | taskset 1 xargs shred"),
    ("shred by busybox xargs", "cat list | busybox xargs shred -u"),
    ("shred by xargs under $HOME", "cat list | $HOME/bin/xargs shred -u"),
    ("truncate by a quoted variable path to xargs", 'cat list | "$B/xargs" truncate -s 0'),
    ("truncate by wrapped xargs after a named one", f"cat list | taskset 1 xargs truncate -s 0 {SCRATCH}/s/ok"),
    ("shred run by find -exec", f"find {SCRATCH}/s -exec shred -u {{}} +"),
    ("find -delete relative after cd", f"cd {SCRATCH}/s && find . -delete"),
    ("find -delete without a path after cd", f"cd {SCRATCH}/s && find -delete"),
    ("truncate relative after cd", f"cd {SCRATCH}/s && truncate -s 0 f"),
    ("shred through a link ln makes first", f"ln -s /home/user/x {SCRATCH}/s/L && shred {SCRATCH}/s/L"),
]


class AskIrreversibleCommandsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command, cwd=None):
        return run_hook(HOOK, bash(command, cwd or self._tmp.name), self._tmp.name)

    def test_irreversible_commands_ask(self):
        for why, command in ASKED:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command), "ask")

    def test_repo_delete_and_unread_rm_are_blocked(self):
        for why, command in BLOCKED:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command), "block")

    def test_reads_pass(self):
        for why, command in PASSED:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command), "pass")

    def test_relative_rm_is_read_from_the_cwd(self):
        self.assertEqual(self.verdict("rm -r x", f"{SCRATCH}/s/w"), "pass")
        self.assertEqual(self.verdict("rm -r ../../../x", f"{SCRATCH}/s/w"), "ask")
        self.assertEqual(self.verdict("rm -r x", "/home/user"), "ask")

    def test_rm_run_by_find_exec_asks_in_the_scratchpad(self):
        # Its targets are what find finds, which the command doesn't name.
        self.assertEqual(self.verdict(f"find {SCRATCH}/s -exec rm -rf {{}} +", f"{SCRATCH}/s/w"), "ask")

    def test_targets_are_judged_by_their_real_path(self):
        into = os.path.join(self._tmp.name, "into")
        os.symlink(f"{SCRATCH}/s", into)
        self.assertEqual(self.verdict(f"rm -r {into}/x"), "pass")
        # The scratchpad doesn't have to exist for its path to be resolved.
        out = os.path.join(self._tmp.name, "out")
        os.symlink("/home", out)
        self.assertEqual(self.verdict(f"rm -r {out}/x"), "ask")

    def test_deletions_outside_the_scratchpad_ask(self):
        for why, command in DELETIONS:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command.format(d="/home/user", s=f"{SCRATCH}/s")), "ask")

    def test_deletions_under_the_scratchpad_pass(self):
        for why, command in DELETIONS:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command.format(d=f"{SCRATCH}/s/d", s=f"{SCRATCH}/s"), f"{SCRATCH}/s/w"), "pass")

    def test_deletions_whose_targets_cannot_be_read_ask(self):
        for why, command in DELETIONS_UNREAD:
            with self.subTest(why, command=command):
                self.assertEqual(self.verdict(command, f"{SCRATCH}/s/w"), "ask")

    def test_relative_deletions_are_read_from_the_cwd(self):
        for command in ("find -delete", "find -name x -delete", "find . -delete", "truncate -s 0 f", "shred f"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command, f"{SCRATCH}/s/w"), "pass")
                self.assertEqual(self.verdict(command, "/home/user"), "ask")

    def test_find_delete_with_a_quoted_pattern_passes(self):
        self.assertEqual(self.verdict(f"find {SCRATCH}/s/d -name '*.log' -delete", "/home/user"), "pass")

    def test_deletions_are_judged_by_their_real_path(self):
        out = os.path.join(self._tmp.name, "home")
        os.symlink("/home", out)
        for command in (f"find {out}/ -delete", f"truncate -s 0 {out}/x", f"shred {out}/x",
                        f"shred {SCRATCH}/../x"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command), "ask")

    def test_rm_with_a_link_made_in_the_same_command_tells_to_split_them(self):
        r = run_hook_process(HOOK, bash(f"ln -s /home {SCRATCH}/s/L && rm -rf {SCRATCH}/s/L/x", self._tmp.name), self._tmp.name)
        self.assertEqual(r.returncode, 2)
        self.assertIn("別の Bash 呼び出し", r.stderr)
