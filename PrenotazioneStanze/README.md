# Prenotazioni stanze

Cuore Immacolato di Maria - oratorio San Filippo Neri

Applicazione per prenotare gli spazi dell'oratorio. Gli utenti scelgono stanza, date di inizio e fine, orari al minuto, gruppo parrocchiale, descrizione facoltativa dell'evento, nome utenza e referente. È possibile ripetere una prenotazione ogni settimana fino alla data indicata, per eventi che durano meno di sette giorni e fino a un massimo di 52 occorrenze; se una delle date non è disponibile, l'intera serie viene rifiutata. Le prenotazioni della stessa stanza vengono confrontate come intervalli di data e ora: le sovrapposizioni sono rifiutate, mentre un evento che inizia esattamente alla fine di un altro è consentito. Il calendario condiviso mostra i dettagli delle prenotazioni, può essere filtrato per stanza e data, ordinato facendo clic sulle intestazioni delle colonne e permette a chiunque di correggere un inserimento. La testata evidenzia data e ora dell'ultima prenotazione inserita. Il calendario mensile di disponibilità mostra anche le festività nazionali italiane. L'area manager protetta permette di aggiungere gruppi, utenti e referenti, filtrare le prenotazioni per stanza e data e annullarle.

## Avvio su Windows

Apri il Prompt dei comandi in questa cartella e avvia:

```cmd
python server.py
```

Quando richiesto, inserisci la password manager (non viene mostrata mentre la digiti). In alternativa puoi impostare `ROOMS_MANAGER_PASSWORD` prima dell'avvio. Apri <http://localhost:8766> e usa il pulsante **Area manager** per accedere. Mantieni aperta la finestra del Prompt dei comandi mentre usi l'app.

Prenotazioni, gruppi, utenti e referenti sono conservati in `data\prenotazioni.json`. Ogni prenotazione viene inoltre esportata in `data\prenotazioni.xlsx`, aggiornato automaticamente a ogni modifica. Nell'area manager si possono aggiungere e rimuovere i gruppi, gli utenti e i referenti disponibili per le nuove prenotazioni.

Il sito include un manifest e le icone per poter essere aggiunto alla schermata Home. In locale apri `http://localhost:8766` dal menu del browser; da un altro dispositivo o dopo la pubblicazione su PythonAnywhere serve un indirizzo HTTPS. Su iPhone/iPad, apri il sito in Safari e scegli **Condividi → Aggiungi alla schermata Home**.

Nota: il calendario è pubblico e rende visibili i nomi di utenza e dei referenti insieme agli altri dati delle prenotazioni. Anche le correzioni sono pubbliche; l'annullamento resta riservato al manager. Rimuovere un elemento lo toglie dalle nuove prenotazioni senza modificare i dati delle prenotazioni già registrate.

## Pubblicazione su PythonAnywhere

Il server espone una callable WSGI tramite `create_wsgi_app`, che serve le pagine e le API senza avviare `ThreadingHTTPServer`. Per pubblicare l'app:

1. Carica l'intera cartella `PrenotazioneStanze` su PythonAnywhere, ad esempio in `/home/<username>/PrenotazioneStanze`. Includi la cartella `public`; per importare prenotazioni esistenti, carica anche `data\prenotazioni.json`.
2. Crea una Web app Python e modifica il file WSGI indicato da PythonAnywhere con un adattamento di questo esempio:

```python
import os
import sys

project_home = "/home/<username>/PrenotazioneStanze"
if project_home not in sys.path:
    sys.path.insert(0, project_home)

from server import create_wsgi_app

application = create_wsgi_app(
    data_directory=os.path.join(project_home, "data"),
    manager_password=os.environ["ROOMS_MANAGER_PASSWORD"],
)
```

Imposta `ROOMS_MANAGER_PASSWORD` nella configurazione WSGI di PythonAnywhere e non inserirla nel repository. L'account deve poter scrivere nella cartella `data`: qui vengono salvati `prenotazioni.json` e `prenotazioni.xlsx`. L'Excel si trova sul filesystem di PythonAnywhere, non sul disco del computer che apre il sito. Le risorse statiche sono servite dalla callable WSGI, quindi non servono mappature statiche aggiuntive.

Per questa versione usa un solo processo WSGI: i token manager e il blocco di sincronizzazione sono in memoria e non sono condivisi tra processi. Non sono necessarie dipendenze Python esterne.

## Personalizzazione

In `server.py` puoi modificare l'elenco:

- `ROOMS`: stanze prenotabili.

## Condivisione in rete locale

Il server, per impostazione predefinita, accetta connessioni solo dal computer che lo ospita. Per renderlo raggiungibile da altri dispositivi della stessa rete, cambia in fondo a `server.py` l'indirizzo `127.0.0.1` in `0.0.0.0`, avvia nuovamente il server e apri `http://INDIRIZZO-IP-DEL-PC:8766` dagli altri dispositivi. Autorizza Python solo sulla rete privata se Windows Firewall lo richiede.

## Link Internet temporaneo

Per una prova puoi usare un [Cloudflare Quick Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/). Installa `cloudflared`, avvia l'app con `python server.py` e, in una seconda finestra, esegui:

```cmd
cloudflared tunnel --url http://localhost:8766
```

Condividi l'indirizzo `https://....trycloudflare.com` mostrato da `cloudflared`. Il PC, il server e il tunnel devono rimanere accesi; l'indirizzo cambia al riavvio. È una modalità temporanea: chiunque abbia il link può inviare prenotazioni e inserire recapiti. Per un uso pubblico continuativo serve un hosting con HTTPS, protezioni antiabuso e accesso riservato ai dati delle prenotazioni. Non esporre direttamente la porta 8766 su Internet.
