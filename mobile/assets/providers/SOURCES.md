# Bank and wallet logos

Each file is named after the provider's `code`. They come from Wikimedia Commons,
which lists every one as public domain (`PD-textlogo`: too simple for copyright),
checked on 25 December 2026. They are still **trademarks** of their owners: use them
only to say which bank or wallet an account is at, and don't recolour or redraw them.

They were trimmed and centred on a white 192x96 tile, shown at 64x32. The admin
(`admin/public/providers/`) and the mobile app (`mobile/assets/providers/`) hold the
same files; change both.

| File | Provider | Source |
| --- | --- | --- |
| `abl.png` | Allied Bank | <https://commons.wikimedia.org/wiki/File:Allied_Bank_Limited_logo_%282026%29.svg> |
| `alfalah.png` | Bank Alfalah | <https://commons.wikimedia.org/wiki/File:Bank_Alfalah_Limited_logo_%282026%29.svg> |
| `askari.png` | Askari Bank | <https://commons.wikimedia.org/wiki/File:Askari_Bank_logo.svg> |
| `bankislami.png` | BankIslami | <https://commons.wikimedia.org/wiki/File:BankIslami_logo_%282024%29.png> |
| `easypaisa.png` | Easypaisa | <https://commons.wikimedia.org/wiki/File:Easypaisa_Digital_Bank_logo.png> |
| `faysal.png` | Faysal Bank | <https://commons.wikimedia.org/wiki/File:Faysal_Bank_Limited_logo_%282026%29.svg> |
| `hbl.png` | HBL | <https://commons.wikimedia.org/wiki/File:Habib_Bank_Limited_logo_%282026%29.png> |
| `hmb.png` | Habib Metropolitan Bank | <https://commons.wikimedia.org/wiki/File:HabibMetro_logo.svg> |
| `jazzcash.png` | JazzCash | <https://commons.wikimedia.org/wiki/File:JazzCash_logo_%282025%29.png> |
| `mcb.png` | MCB Bank | <https://commons.wikimedia.org/wiki/File:MCB_Bank_Limited_logo_%282026%29.svg> |
| `meezan.png` | Meezan Bank | <https://commons.wikimedia.org/wiki/File:Meezan_Bank_Limited_logo_%282026%29.svg> |
| `scb.png` | Standard Chartered | <https://commons.wikimedia.org/wiki/File:Standard_Chartered_%282021%29.svg> |
| `silk.png` | Silkbank | <https://commons.wikimedia.org/wiki/File:Silkbank_logo_%282023%29.png> |
| `soneri.png` | Soneri Bank | <https://commons.wikimedia.org/wiki/File:Soneri_Bank_logo.png> |
| `ubl.png` | UBL | <https://commons.wikimedia.org/wiki/File:United_Bank_Limited_logo.svg> |

No freely licensed logo was found for Bank AL Habib, Dubai Islamic Bank, JS Bank,
National Bank of Pakistan, NayaPay and SadaPay, so the apps show their short name in
the same place. To add one: put the file in both folders, list its code in
`admin/src/lib/client/providers.ts` and `mobile/src/ui/ProviderLogo.tsx`, and add its
source here.
