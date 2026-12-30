# Letting other people use Kirinuki

There are three ways, from easy to thorough:

| Who should connect | Do this |
|---|---|
| People on your own network | In the installed program: **Settings, This computer, Allow connections from the local network**, then **Create connection code**. They type the code in their own Kirinuki, or open the link in a browser. Nothing else on this page is needed |
| A few people anywhere | The same, over a private network such as [Tailscale](https://tailscale.com). Everybody installs it, and the code uses your address in it. It encrypts the traffic |
| Anybody | A server with its own web address, as described below |

A code works once, within 7 days, and gives an account of one's own. Nobody sees another person's videos.

On your own network the traffic is not encrypted, so do this only where you trust the network, and never open the port to the internet. For that, put a web server with HTTPS in front of the app.

## What you need

- Kirinuki on a computer that stays on: from the source with `./install-service.sh`, or from the package with `kirinuki serve`.
- A domain name that points to it, or a private network such as Tailscale that gives it a name and a certificate.
- [Caddy](https://caddyserver.com), or any other web server that can pass requests on.

## Steps

1. Put the public address in `data/env`:

       KIRINUKI_URL=https://clips.example.com

2. Start the app so that it stays running: `./install-service.sh`. Both it and `./run.sh` read `data/env`.
3. A complete `Caddyfile`:

       clips.example.com {
           reverse_proxy 127.0.0.1:8765
       }

   Caddy gets the certificate, and passes on visitors' addresses, which the limits on repeated sign-in attempts need.
4. Set up email, so that people can confirm their address: add your mail provider's server to `data/env`, restart, and press **Send test email** under **Admin, Server**.

       KIRINUKI_SMTP=smtp://user:password@mail.example.com:587?from=clips@example.com

5. In the app, open **Admin** and choose who can create an account, and how much each person may upload.
6. Open the public address from another device, sign in, and check that **Admin, Server** says the address is encrypted.

In WSL, Windows does not pass outside traffic to port 8765. Run Caddy on Windows, where `127.0.0.1:8765` works, and allow ports 80 and 443 in Windows Firewall.

## Settings

Set these in the environment or in `data/env`.

| Name | Meaning |
|---|---|
| `KIRINUKI_URL` | The address people use. Needed for links, secure cookies and the Premiere download |
| `KIRINUKI_SMTP` | Mail server, such as `smtp://user:password@mail.example.com:587?from=clips@example.com`. Turns on email confirmation and password reset. Encode special characters in the password, such as `%40` for `@` |
| `KIRINUKI_ENGINE` | `large` or `small`. Otherwise it is chosen once, by whether there is a graphics card. A server without one that has a machine with one needs `large` |
| `KIRINUKI_MODELS` | Folder with the networks, for computers without internet |
| `KIRINUKI_DATA` | Where accounts, uploads and index data are kept. Default `data/` |
| `KIRINUKI_PORT`, `KIRINUKI_HOST` | Where the app listens. Default 8765 on 127.0.0.1 |
| `KIRINUKI_HOSTS` | More host names to accept, separated by commas |
| `KIRINUKI_UPDATES` | Another place to get updates from, for your own copy of the project: an address with `releases.json` in the form GitHub uses, and the files it names under that address |
| `KIRINUKI_CACHE_MB` | Space for thumbnails and previews. Default 300 |
| `KIRINUKI_PLAYERS` | How many videos may be converted for playing at the same time. Default 6 |
| `KIRINUKI_NETWORK_CACHE_GB` | Space for parts of files on network folders and in the bucket, per folder. Default 10 |
| `KIRINUKI_SERVER`, `KIRINUKI_KEY` | Only on machines that work for a server elsewhere. See [More machines](#more-machines) |
| `KIRINUKI_WORK_CACHE_GB` | Space on such a machine for videos it is working on. Default 20 |

With `KIRINUKI_URL` set, clips for Premiere are always downloaded by the panel. Without it, an admin's clips are saved straight into the Videos folder of the computer Kirinuki runs on.

Who can join, upload limits, compression, backups and folder scans are changed in the app, under Admin.

## Uploads and compression

- Uploads arrive in pieces. After a dropped connection they continue by themselves. After closing the page, choose the same file again and it continues where it stopped. Unfinished uploads are deleted after 7 days without progress.
- Each upload is compressed after indexing, if that saves at least 15%: the picture to HEVC, and lossless sound to Opus. The original is then deleted. Users cannot turn this off. They are told before their first upload and in the upload window, and the terms say it too. Administrators choose it for each upload.
- Videos that are HEVC or AV1 already are left as they are, unless **Compress HEVC and AV1 videos** is on.
- Under **Admin, Server** administrators change the default, the quality and the encoder preset, and decide separately whether users can turn compression on or off and whether they can change the encoder settings.
- A file somebody uploads twice is stored once. Files are never compared between people.
- Videos in linked network and cloud folders are never compressed.

## More machines

Indexing, speech to text and compression can run on other computers with a graphics card, so the server itself needs none.

1. Under **Admin, Hardware**, add a machine. You get two lines, shown once.
2. On the other computer, install the same version of Kirinuki and put the two lines in its `data/env`.
3. Run `./install-service.sh --worker` there. To try it first: `./python.sh -m kirinuki worker`.
4. If the server has no graphics card, turn off **Process tasks on this server**.

**Simultaneous tasks per machine**, on the same page, lets a machine with a graphics card work on up to three heavy tasks at once: AI on the card, faces and on-screen text on the processor, and compression on the card's video encoder. The default is one. A further task starts only while 3 GB of memory is free.

The machine connects to the server, so it needs no open ports. It asks for work, fetches the video, and sends back the result. If it stops, its work goes to another machine after 90 seconds. Its key can read every video that is waiting for work, so use only machines you control, and remove a lost one under **Admin, Hardware**. It refuses to connect without HTTPS.

## User folders

Every user has one private folder on the server and can access only that, plus the network and cloud services they connect themselves. Adding other folders on the server (**Server folder**) is limited to administrators, and the server enforces this for every request.

- **Root:** under **Admin, Storage**, **Change root** selects the folder that contains the user folders, for example on a larger drive. It must be empty, or a new folder. Existing user folders are moved there. Each is named by account ID; **Admin, Accounts, Manage** shows the path. The default is `data/uploads`.
- If the drive with the root is not connected, uploads are suspended, and nothing is written in its place.
- Use the root for Kirinuki only. It cannot be linked as a server folder, not even by an administrator.
- **Revoking administrator rights** also blocks the server folders that person had added. Index data is kept, and access returns if the rights are granted again.

## Uploads in cloud storage

Works with Amazon S3, Cloudflare R2, Backblaze B2, Wasabi, DigitalOcean Spaces, MinIO, and others that speak S3. Accounts and index data stay on the server.

1. Make a private bucket, and an access key that can reach only that bucket.
2. Under **Admin, Storage**, enter them. Kirinuki writes, reads and deletes a small test file before it accepts them.
3. **Save the recovery key** somewhere that is not this server. File contents and names are encrypted before they leave the server. If the server is lost and you do not have this key, nobody can read the videos again. Daily backups do not contain it.
4. Press **Move uploads to the bucket**. People can go on working. Copies on the server are removed only after everything has been compared. You can move back the same way.

To move to a new server: restore a backup there, then connect the bucket under **Admin, Storage** with the recovery key.

Playing and downloading go through the server, so its connection has to carry that traffic, and some services charge for data leaving the bucket. Showing the bucket needs FUSE (`sudo apt install fuse3`).

## Terms and privacy

The app comes with terms of use and a privacy notice, which everybody accepts when signing up. Enter who runs the service, a contact address and the country under **Admin, Server**. Until then the pages say that this is missing. The texts describe what the app does, but they are a starting point: **have a lawyer check them** before you open to the public.

## What protects people from each other

- Every request for a video, clip, bin or job checks that it belongs to the person asking. Admins see how much others store, not what.
- Passwords are stored as Argon2 hashes. Session cookies, keys and links are stored only as fingerprints.
- Everybody who signs up gives an email address, and can do nothing until they open the link sent to it. One confirmed address belongs to one account. Accounts not confirmed within 7 days are deleted. Signing up with somebody else's address reveals nothing, and tells the owner.
- Without email, people who sign up wait until an admin presses **Approve** under **Admin, People**. People with an invitation do not wait.
- Repeated sign-in attempts are slowed per person and address. New accounts, emails and linking codes are limited too.
- Users can connect cloud services and servers with a public address. Devices on the server's own network, such as a NAS, can be added only by users who are on that network at the time, where they could reach the device without Kirinuki. From outside this is refused, so nobody can use the app to get into your network. A connection that was added at home keeps working for its owner on the way. Change it under **Admin, Server**.
- Kirinuki goes by the visitor's address, and refuses when it is not sure. Users then cannot add local devices, although they are at home: when they open the public address and it leads through a tunnel, in Docker or WSL when all visitors seem to come from the host, and over a VPN such as Tailscale. They should open the server's local address, or an admin adds the device. If a web server on another computer is in front of Kirinuki, it has to pass on visitors' addresses (`X-Forwarded-For`); otherwise everybody seems to be on your network, so choose **Cloud services and servers with a public address** in that case.
- Passwords for connections are in `data/storage`, readable by the app alone. They are scrambled, not encrypted, so protect that folder.
- Uploads must be real videos or photos. Playlists that point to other files are refused, and the video tools may open nothing but the file itself: no network addresses and no other files.
- A machine that does work has its own key, which can only fetch and return work.
- A review link opens the clips of one bin and nothing else, always at the same two sizes. It ends after 14 days unless its owner chooses otherwise, and can have a password. Its address is stored readably, so that the owner can copy it again.
- The first account, which becomes the admin, can only be made on this computer itself.
- Premiere and assistants get their own keys. A key cannot delete videos, upload, compress or change an account.

What it does not protect against, and what you can do:

- **Files on the server's disk are not encrypted by Kirinuki.** Anybody with access to the server or its disks can read them. Turn on disk encryption, which most hosting companies offer. Uploads in a bucket are encrypted.
- **You can reach everything.** The app does not show you other people's videos, but whoever controls the server could open the files. The privacy notice says so.
- **There is no two-step sign-in.** Use a long password for the admin account that you use nowhere else.
- **Nobody outside has tested its security.** Have that done before you store strangers' videos.
- Keep the system and Kirinuki up to date, allow only ports 80 and 443 in, and run the app as a user without other rights.

## Looking after it

- **Updates** are under **Admin, Server**. Kirinuki fetches the new version, compares it with the release's checksums, lets it open a copy of the database, and only then closes and starts again as the new version. If any of that fails, the old version stays. A copy made with git moves to the version's tag, unless its files were changed by hand. On a machine that only does work for a server, stop it, run `kirinuki update` (or `./python.sh -m kirinuki update`), and start it again.
- **Backups** are made daily in `data/backups`, unless you turn that off under **Admin, Backups**. Before an update there is always one. They hold accounts, bins and index data. They do not hold videos, sign-ins for network and cloud storage, or the bucket's recovery key. They are on the same disk, so copy them somewhere else, encrypted. Restore with `./python.sh -m kirinuki restore FILE` while the app is stopped.
- **Monitoring:** `GET /api/health` answers 200 while all is well.
- **Logs** are in `data/logs`, and under Admin, Log. When something fails, people see a reference number that is also in the log.
- **Upgrades:** the database is upgraded when the app starts, after a copy is saved as `before-upgrade-...db`. That copy is deleted after 30 days. Upgrade other machines at the same time: a machine with another version gets no work.

## Limits

- Accounts, search, playing and downloads run on one server. Only indexing, speech and compression can be spread over more machines. The queue is first come, first served.
- Every open player that needs converting uses the graphics card or processor while it runs ahead of the viewer.
- Commands on their way to Premiere are kept in memory, so run a single copy of the app.
- Cloud buckets and other machines were tested against stand-ins on one computer (rclone's own S3 server, a second copy of the app), not yet with the real services. Try each with test data first.
- You are the one storing other people's videos, so you also need a way to handle complaints and requests to remove something.
