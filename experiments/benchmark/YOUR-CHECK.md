# Your check: 20 sentences

Judge each sentence against its source document, before opening `verdicts.json`, `RESULTS.md` or `key.json`.
The sample was not drawn at random: it deliberately includes harder cases.

Write one letter after each arrow:

- `S`: the source backs everything the sentence says
- `P`: the main point is backed, but a detail is added, stretched or loses a condition that matters
- `U`: the source contradicts it or does not say it

## What will change in Git 3.0, and what will people have to do about it?

Source: `C:/Program Files/Git/mingw64/share/doc/git-doc/BreakingChanges.adoc`

**12.** Users who rely on implicit discovery of bare repositories can restore the previous behavior by setting safe.bareRepository=all in their configuration.

→ 

**18.** Git 3.0 will remove support for the --stdin option in the name-rev command.

→ 

**23.** The change to safe.bareRepository is to prevent attackers from tricking users into running malicious hooks in embedded bare repositories.

→ 

**24.** The removal of core.preferSymlinkRefs=true is motivated by the fact that symbolic links are not supported on some platforms.

→ 

## Is it safe to keep a Git repository in a cloud-synced folder, and what is recommended instead?

Source: `C:/Program Files/Git/mingw64/share/doc/git-doc/gitfaq.adoc`

**27.** Cloud-sync services can cause data loss because they sync file by file without understanding the structure of a Git repository, particularly if syncing occurs while the repository is being updated.

→ 

**31.** Storing a Git repository in a cloud-synced folder is not safe, as it can lead to corruption, including missing objects, changed or added files, and broken refs.

→ 

**33.** Cloud-sync services risk data loss because they sync file by file without understanding the repository structure, particularly if syncing occurs during updates.

→ 

**38.** Syncing working trees in a cloud-synced folder is risky because it bypasses Git's normal integrity checking.

→ 

## What can go wrong when using several Git worktrees, and how do you avoid or fix it?

Source: `C:/Program Files/Git/mingw64/share/doc/git-doc/git-worktree.adoc`

**47.** Locking a worktree prevents it from being pruned, moved, or deleted, though the --force option can override these safeguards.

→ 

**49.** You can use git worktree remove to clean up worktrees, but only if they are clean.

→ 

**53.** While some refs are shared, others like HEAD are specific to individual worktrees, and repository configuration is shared by default unless worktreeConfig is enabled.

→ 

## What does free-threaded Python cost in speed and memory, and what are its known limitations?

Source: `C:/Python314/Doc/html/howto/free-threading-python.html`

**56.** Known limitations include thread-safety issues when accessing frame.f_locals from an executing frame or using the same iterator object across multiple threads.

→ 

## When is Python's pickle unsafe, and what can be done to reduce the risk?

Source: `C:/Python314/Doc/html/library/pickle.html`

**76.** If you need to pass untrusted data between different parties, consider using a secure serialization format like JSON.

→ 

**78.** The pickle module is not secure against erroneous or maliciously constructed data.

→ 

**83.** Specifically, the Unpickler class can be subclassed and the find_class method overridden to restrict globals to a safe subset or forbid them entirely.

→ 

## How do Python virtual environments work, and why should they not be moved or shared?

Source: `C:/Python314/Doc/html/library/venv.html`

**85.** The underlying mechanism relies on platform-specific implementation details, such as shell functions or scripts.

→ 

## Which tempfile functions should be avoided, and how do the alternatives differ in cleanup and security?

Source: `C:/Python314/Doc/html/library/tempfile.html`

**102.** The functions mkstemp() and mkdtemp() should be avoided for automatic management because they are lower-level functions that require manual cleanup.

→ 

**106.** The user of mkstemp() is responsible for closing the file descriptor and deleting the temporary file, whereas TemporaryFile() and NamedTemporaryFile() can handle cleanup automatically, such as when using a context manager.

→ 

## Which hashlib functions are suitable for storing passwords, and what settings are recommended?

Source: `C:/Python314/Doc/html/library/hashlib.html`

**108.** General-purpose cryptographic hash functions like SHA-256 or BLAKE2 and naive algorithms like sha1 are not suitable for password storage because they lack resistance to brute-force attacks.

→ 

**118.** General-purpose cryptographic hash functions like BLAKE2 or SHA-256 and naive algorithms like sha1 are not suitable for password storage because they lack resistance to brute-force attacks.

→ 
