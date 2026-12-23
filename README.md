Elprisnotis.
Ett system som kollar elpriset var 15:e minut och skickar en notis till Discord när priset går under en gräns.

En kul grej som svågern tog upp nu när elpriset har sjkutit i höjden. 
Kollade lite snabbt olika möjligheter om man skulle bygga en mobilapp eller skapa en webbsida etc för vad som är enklast (för mig) att göra samt ett kul test.
Finns positiva sidor av att bolla med AI om vad som är smidigast!

Filerna

.github/workflows/elpris-notis.yml — schemat och instruktionerna. 
Kör elprisnotis.py var 15:e minut på GitHubs servrar, och skickar in hemligheten DISCORDWEBHOOKURL som miljövariabel. 
Innehåller också gränsen (MAXORE: "150"), elområdet (AREA: "SE3") och momsen (VAT: "0.25"). Allt du vill justera ändrar du där.

elprisnotis.py — själva logiken. Hämtar dagens priser från elprisetjustnu.se, letar upp kvarten som täcker nu och räknar om till inkl. 
moms och skickar till Discord om priset ligger under gränsen.

Flödet

``text
GitHub Actions (cron, var 15:e minut)
    → elprisnotis.py hämtar prisfilen för svenskt datum
      (https://elprisetjustnu.se/api/v1/prices/ÅÅÅÅ/MM/DDSE3.json)
    → hittar kvarten som täcker nu
    → räknar: SEKperkWh × 100 × 1,25 = öre/kWh inkl. moms
    → under 150 öre? POST till Discord-webhooken
      över 150 öre? ingenting händer
`

Inställningar du kan ändra

| Vad | Var | Nuvarande |
|---|---|---|
| Prisgräns | MAXORE | 150 öre/kWh inkl. moms |
| Elområde | AREA | SE3 |
| Moms | VAT | 0,25 |
| Intervall | cron-raden | var 15:e minut |

Felen vi stötte på

DISCROD i stället för DISCORD. Felstavat hemlighetsnamn. Skriptet hittar då ingen webhook och avbryter med "DISCORDWEBHOOKURL är inte satt". 
Felet ger inget eget meddelande om namnet — variabeln blir bara tom. Jämför tecken för tecken om det händer igen.

Tidszonen. GitHub Actions kör i UTC, men API:et adresseras med svenskt datum. 
Vid midnatt svensk tid är det fortfarande dagen innan i UTC, så den gamla koden hämtade fel dygns fil och hittade ingen kvart som täckte "nu" — exitkod 2 och rött kryss. 
Rättat: skriptet räknar uttryckligen i Europe/Stockholm och provar gårdagens fil som reserv.

Fel URL-format. Första versionen byggde adressen som 2026/12-23SE3.json — med bindestreck. Rätt är 2026/12/23SE3.json, med snedstreck. 
Fel format gav 404 varje körning.

Schemat startade inte direkt. Ett nyskapat repo kan vara tyst i upp till ett dygn innan cron triggar. Inget var fel på filen, det var bara fördröjning.

Exitkod 2 räknas nu som godkänt. Priset är inte publicerat vid midnatt, vilket är normalt, så det ger inte längre rött kryss eller meddelande i mail.

Så läser du loggen

Gå till Actions-fliken och klicka på en körning. Under steget "Kolla priset och skicka notis" står en av tre rader:

• SE3 2026-12-23 12:00-12:15: 118.8 öre/kWh inkl. 25% moms (gräns 150) följt av Notis skickad till Discord. → allt fungerar.
• Samma rad följt av Över gränsen — ingen notis skickas. → också rätt, priset var bara för högt.
• Hittar ingen kvart som täcker nu... → priset för dagen är inte publicerat än, vanligt vid midnatt. Grön körning, ingen notis.

Att komma ihåg

Tysta dagar är normalt. Med gränsen på 150 öre skickas notiser bara de kvartar priset ligger under. 
Inga Discord-meddelanden betyder oftast att priset legat högt, inte att systemet är trasigt.

Spotpriset är inte din elkostnad. 118 öre inkl. moms är elbörsens pris. Påslag från elbolaget, energiskatt och elnätsavgifter tillkommer och beskattas också.

Ditt dator behöver inte vara på. GitHub kör allt. Det går att köra python elprisnotis.py lokalt i VS Code för att testa, men i drift sköter Actions det.

Publikt repo kör schemat för evigt; privat stängs av efter 60 dagars inaktivitet. Du kör publikt nu, så inget att tänka på.
