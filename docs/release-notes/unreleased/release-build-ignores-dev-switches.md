## Release builds no longer accept development-only switches

The desktop app now ignores the environment settings that exist only for development and testing: the test license key, the local Pro component folder, the test release key, and the option that turns off local session authentication. Starting a release build with the last one now exits with a short message. Source checkouts and the pip package behave as before, so development workflows are unaffected.
