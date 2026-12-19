# Human steps nix cannot perform. Published to the host's `manual.steps` option
# when the consuming configuration declares one (a manual renderer); no-op otherwise.
{ config, lib, options, ... }:
{
  config = lib.optionalAttrs (options ? manual.steps) {
    manual.steps = lib.mkIf config.services.screentime-backup.enable ({
      screentime-backup-fda = {
        title = "ScreenTimeBackup.app Full Disk Access";
        owner = "screentime-backup";
        desktop = true;
        body = ''
          System Settings → Privacy & Security → **Full Disk Access** → **\[+]** →
          `/Applications/ScreenTimeBackup.app`, toggle on. Activation re-signs the app with the
          same stable certificate every rebuild, so the grant persists. Verify:
          `launchctl kickstart -k gui/$(id -u)/com.alexmiller.screentime-backup`, then check
          `~/Library/Logs/screentime-backup.log` for a `backup OK` line (`cannot read` means
          the grant is missing).
        '';
        verify = "grep -q 'backup OK' ~/Library/Logs/screentime-backup.log";
        redo = "On a replacement Mac.";
      };
    }
    );
  };
}
