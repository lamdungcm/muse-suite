================================================================
  MUSE SUITE v1.0.0 — HUONG DAN SU DUNG & Phat Trien Thuong Mai
================================================================

1. THANH PHAN DA CAI DAT SAN:
   - MuseSuite.exe                : Trung tam dieu khien ca 3 cong cu & kiem tra moi truong.
   - apps\muse-studio\            : MuseStudio.exe (Web UI Muse Tool) & MuseTool.exe (CLI) tu dong BlueStacks.
   - apps\inbox-viewer\           : InboxViewer.exe (Doc thu Hotmail/Outlook qua OAuth2 IMAP & lay OTP).
   - apps\muse-http\              : MuseRegisterHTTP.exe (Dang ky Muse thuan HTTP + Chrome 152 + Mihomo).
   - apk\                         : Muse+from+Meta_18.0.0.14.161_APKPure.apk & Urban_VPN_v2.2.2.apk.
   - BlueStacks_nxt\              : Du lieu BlueStacks 5.22.166.1003 + Android 11 (Rvc64) da cau hinh ADB san.
   - data\muse-http\bin\mihomo.exe: Nhan proxy chain cho Muse Registration Studio (HTTP).

2. CAC FILE DU LIEU CHINH (nam ngay trong thu muc cai dat):
   - tk.txt            : Danh sach tai khoan dau vao (email|mail_password|refresh_token|client_id).
   - tempmail_created.txt : Danh sach tai khoan TempMail (mail.tm) da tao thanh cong.
   - ref.txt           : Kho ma moi (email|ma_moi|so_luot, toi da 25 luot/ma).
   - ket_qua.txt       : Nhat ky ket qua tao tai khoan (DONE / FAIL).

3. CACH CHAY TREN MAY MOI:
   - Buoc 1: Dien danh sach mail vao file tk.txt.
   - Buoc 2: Mo "Muse Suite" tu Desktop hoac Start Menu.
   - Buoc 3: Kiem tra bang trang thai (BlueStacks 5, Rvc64, Driver, ADB, APK phai bao xanh).
             Neu Driver bao chua chay hoac may moi bat Hyper-V: bam "Cau hinh lai BlueStacks".
   - Buoc 4: Bam "Mo Web" tai cong cu muon su dung:
             * Muse Tool (BlueStacks)   : http://127.0.0.1:8770
             * Outlook Inbox Viewer   : http://127.0.0.1:8765
             * Muse Registration HTTP : http://127.0.0.1:8787

4. LUU Y QUAN TRONG VE BLUESTACKS TREN MAY KHAC:
   - Yeu cau bat Virtualization (VT-x / AMD-V) trong BIOS.
   - Neu may dich bat Hyper-V / Memory Integrity va BlueStacks khong khoi dong duoc,
     hay tat "Memory Integrity" trong Windows Security hoac dung "HD-EnableHyperV.exe"
     trong C:\Program Files\BlueStacks_nxt.
   - Khong xoa instance goc "Rvc64" trong BlueStacks Multi-Instance Manager.

5. NHAT KY LOI (LOGS) & SAO LUU TU DONG (BACKUPS):
   - logs\sessions\                : Nhat ky tong hop hang ngay (session-YYYYMMDD.log).
   - logs\tabs\                    : Chi tiet tung thao tac theo tung tab/nick (an mat khau ***).
   - logs\apps\                    : Log khoi dong/loi cua Hub & tung app con.
   - data\muse-studio\work\errors\ : Anh chup man hinh (.png), cay UI (.xml) va metadata (.meta.json) khi gap loi.
   - backups\                      : Tu dong sao luu tk.txt, ref.txt, ket_qua.txt, work\*.json, bluestacks.conf
                                     truoc moi lan chay batch, mo nick, check video hoac cau hinh BlueStacks.
   - Tren MuseSuite.exe co nut "Sao luu ngay" va "Xuat goi Log loi (.zip)" (tu dong loai tru tk.txt & secret.key)
     de gui kiem tra loi tu may khac nhanh chong, an toan.

6. REBUILD PHIEN BAN THUONG MAI:
   - Toan bo ma nguon, script dong goi va file Inno Setup (.iss) nam trong thu muc
     MuseSuite-Builder. Chi can chay:
       powershell -ExecutionPolicy Bypass -File .\scripts\build_all.ps1 -Version "1.1.0"
