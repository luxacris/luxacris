# Contributing

Thank you for taking the time. Bug reports and ideas are welcome as
[GitHub issues](https://github.com/luxacris/luxacris/issues).

**Pull requests are not accepted.** The project takes no outside code, so a pull request is closed
without being merged. This says nothing about the quality of your work. If you have found a fix,
describe it in an issue: a clear description of the problem and of what changes is often all it takes.

## Report a bug

1. **Check the version.** Windows Settings ▸ Apps lists it as `Lux Acris <version>`. If a newer
   [release](https://github.com/luxacris/luxacris/releases) exists, try it first.
2. **Check the [troubleshooting page](docs/user-guide/troubleshooting.md).** Many problems have a
   known answer there.
3. **Save the diagnostics.** In the local player, right-click the video (or the home page, with no
   video open) and choose **Save diagnostics…**. It writes a text file, `Player diagnostics <date>
   <time>.txt`, with your Windows version, graphics card and driver, displays, the decoder, what the
   player processes and how long each step takes, dropped frames, your settings and recent warnings.
   It leaves out file and folder names, web addresses, searches, video IDs and
   your user name.
4. **Save the Playback log.** Right-click the video, choose **Playback log**, then **Save…**. In the
   browser player, the Playback log is in the right-click menu too. The saved log leaves out web
   addresses and writes your user folder as `%USERPROFILE%`. An ordinary YouTube address can keep its
   video ID. A private or unclassified browser video appears as `<hidden>`. File names stay in the
   log, so read it first.
5. **[Open an issue](https://github.com/luxacris/luxacris/issues/new/choose)** with the **Bug report**
   form, and attach the two files.

A good report also says:

- what you did, step by step, and what happened;
- what you expected instead;
- whether it happens with every video or only some, and the video's format: the **Input** line of the
  Playback info overlay (press **I**) gives it;
- whether it still happens with **Compare** (press **B**), which turns the picture processing off.

Please describe the video by its format, not its title, and do not attach copyrighted video.

## Suggest a feature

[Open an issue](https://github.com/luxacris/luxacris/issues/new/choose) with the **Feature request** form. Say what you want to do and why: the need helps more
than a finished design.

## A security problem

Please do not report it in a public issue. [SECURITY.md](SECURITY.md) says how to report it privately.
