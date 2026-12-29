# Network and cloud folders

On the Search page, press **+** above the files, then **Network or cloud storage**. The first time, an admin downloads [rclone](https://rclone.org) there with one click. Kirinuki uses it to reach other storage.

There are two ways to use a connection:

- **Add folder** to the tree. The videos stay where they are and are read over the network.
- **Sync** a folder in the tree with one on the connection: right-click it, then **Set up sync**. The files are then in both places.

## What to choose

| You have | Choose | You need |
|---|---|---|
| Windows shared folder | Windows, Mac or NAS share | The computer's IP address, and a Windows user name and password |
| Mac with File Sharing on | Windows, Mac or NAS share | The Mac's IP address. Turn on Windows File Sharing for your account under File Sharing, Options |
| Synology, QNAP, TrueNAS, Unraid, Samba | Windows, Mac or NAS share | The IP address, and a user on the NAS |
| Linux or Mac with remote login | Linux, Mac or server over SSH | Address, user name, and password or private key |
| Nextcloud, ownCloud | WebDAV or Nextcloud | The WebDAV address from its settings, and an app password |
| NFS | Not supported directly | Mount it in the system, then an admin adds it as a folder on the server |

You can paste `\\nas\videos` or `smb://nas/videos` as the address. Kirinuki in WSL often cannot find computers by name, so use the IP address.

## Storage on another network

The server running Kirinuki makes the connection, not the browser. So a device on the server's network can be added by its local address, by admins from anywhere and by other users while they are on that network too. If the NAS is in another place, either

- put both on a private network such as Tailscale and use the address it gives (best), or
- forward the SSH port on the NAS's router and connect over SSH to the public address.

Do not forward port 445. Windows file sharing on the open internet is attacked within minutes.

## Google Drive, OneDrive and Dropbox

These only let registered apps in, so an admin registers this Kirinuki once with each. It is free, and the steps are shown in the app when you choose the service. Afterwards everybody can sign in to their own account.

- They accept only addresses that start with `https://` or `http://localhost`. Open Kirinuki that way, and if you change its address later, change it there too.
- Google shows a warning that the app is not verified. For your own use, continue past it. To offer it to more than 100 people, Google has to verify the app.
- Publish the Google app. While it is in testing, sign-ins end after 7 days.

If Kirinuki runs on your own computer and Google Drive for desktop is installed there, you can also add its folder as a folder on the server.

## Sync

| Direction | What happens |
|---|---|
| Back up to the service | New and changed files are copied there |
| Bring in from the service | New and changed files are copied here and indexed |
| Keep both the same | Changes, new names and deletions go both ways. If both sides changed a file, both versions are kept |

The first two leave deleted files alone unless you turn on **Propagate deletions**.

Files that are replaced or deleted go to `.kirinuki-trash` on their own side. Kirinuki empties it after 30 days on the server and on folders in the tree; on a service that is only synced, empty it yourself. A sync stops without changing anything if one side is suddenly empty, or if an unusual number of files would be deleted.

## Good to know

- Index data and bins survive renaming and moving, also when you do it in another application: use **Rescan for changes** afterwards.
- Work on a network folder waits while the folder is offline, and carries on when it is back.
- In WSL, videos on network folders are decoded by the processor, because Windows programs cannot read them there. Indexing them is slower.
- Videos on network folders are never compressed. Moving, renaming and deleting them in the tree changes the real files. Search data, thumbnails and bins are kept on the server, and nothing extra is written to your folder except `.kirinuki-trash`.
- WebDAV and FTP do not reliably keep file times, so syncs with them compare sizes only.
- Showing network folders needs FUSE: `sudo apt install fuse3` on Linux, macFUSE on a Mac. Syncing works without it.

## Keeping uploads in cloud storage

That is something else: it moves the videos people upload from the server's disk to a bucket, for everybody at once. See [HOSTING.md](HOSTING.md#uploads-in-cloud-storage).
