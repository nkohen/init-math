# What init-math is not

A short page for deciding whether init-math suits you. It sets up a project in which AI
agents work under checks you can read. It does not change what an AI agent is.

**It is not autonomous research.** You choose the questions: an agent works only on a
question you have activated, and only you promote a finding from "proposed" to a result you
rely on. The agents propose, compute, search and draft; you decide what is worth doing and
what counts. A project left running without you produces records and drafts, not accepted
mathematics.

**It is not an author.** Nothing it writes is a paper you can put your name to unread.
Reviewers check a draft's claims, citations and proofs, and a passing review is evidence,
not a referee's acceptance. If you submit work, you are the one who has read it, understood
it and stands behind it, and the rules of your journal and your institution on AI assistance
still apply.

**A second model is not a second person.** The reviewers are separate agents started
without the author's context, which catches errors the author is blind to. But they are
language models, often from the same family as the author, and they share its habits and
blind spots. They miss real errors (the project's own measurements of its reviewers show
misses, and no measured rate is a promise about your problem), and they sometimes pass an
argument that sounds right. Agreement between agents is weaker evidence than agreement
between independent mathematicians. Read what matters yourself, and ask a colleague about
anything you would not stake your name on.

**It is not a proof checker.** Only a formal proof assistant (Lean, if you use it)
certifies a proof, and only of the statement that was formalized. The scans and reviewers
catch routine defects and many errors; they do not certify anything.

**It is not a literature database.** The agents search and read sources, and a check script
can compare a cited arXiv or Crossref record with what the project pinned. Citations can
still be wrong or out of date. Check the ones a result depends on against the source.

**It is not a guarantee of safety.** The safety guard refuses a list of specific mistakes
(recursive deletes, force pushes and the like). It does not stop a determined bypass and
does not replace backups or a sandbox for untrusted code. A fetched paper or web page can
carry text meant to steer an agent; see [SECURITY.md](../SECURITY.md).

**It is not finished.** It is version 0.x software with rough edges. Its checks are
measured on small benchmarks, not on your field, and some are not measured at all.
[MODULES.md](MODULES.md) says which checks exist on which agent program.

What it is: a record that survives between sessions, a working discipline the agents follow
and can be checked against, reviewers that make a class of mistakes less likely, and a
project that is plain files you can read, edit and keep.
