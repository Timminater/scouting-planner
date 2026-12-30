const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    headless: true,
  });
  const errors = [];
  try {
    for (const viewport of [{ width: 1278, height: 660 }, { width: 390, height: 844 }, {width: 320,height: 580}]) {
      const page = await browser.newPage({ viewport });
      page.setDefaultTimeout(5000);
      page.on("pageerror", error => errors.push(error.message));
      await page.setContent("<scouting-ruimteplanner></scouting-ruimteplanner>");
      await page.addScriptTag({ path: "custom_components/scouting_planner/frontend/card.js" });
      await page.evaluate(() => {
        const card = document.querySelector("scouting-ruimteplanner");
        window.messages = [];
        card.setConfig({});
        card.hass = {
          config: { time_zone: "Europe/Amsterdam" }, states: {"climate.test": {attributes:{min_temp:10,max_temp:20,target_temp_step:0.1}}},
          connection: { subscribeMessage: async () => () => {} },
          callWS: async message => {
            if (message.type === "scouting_planner/view") return {
              version: 1, timezone: "Europe/Amsterdam", control: false, events: window.saved || [],
              rooms: { kabouterzaal:{name:"Kabouterzaal",idle:13,climate:"climate.test",rev:"a"},welpentaboe:{name:"Welpentaboe",idle:13},kaboutertaboe:{name:"Kaboutertaboe",idle:13},keuken:{name:"Keuken", idle:13, archived:false}, tussenzaal:{name:"Tussenzaal", idle:13, archived:false},welpenzaal: { name: "Welpenzaal", idle: 13, archived: false } }, status: {},
            };
            window.messages.push(message);
            if (window.conflict && !message.preview && message.action==="edit") {
              window.saved[0].rev="newrev";
              window.saved[0].title="Nieuwe titel";
              throw {code:"stale",message:"Intussen gewijzigd"};
            }
            if (message.preview && message.payload.title === "Ongeldig") throw Error("De eindtijd moet na de starttijd liggen.");
            if (!message.preview && message.action === "create") {
              const end = Date.parse("2027-01-04T20:00Z")/1000;
              const planned = { welpenzaal:end, keuken:end+3600 };
              window.saved = [{...message.payload, end, start:end-7200, key:"2027-01-04", id:"test", rev:"one", planned_ends:planned, ends:planned,month_start:"2027-01-04"}];
            }
            return { shared_rooms: message.payload.title === "Overlap" ? ["Keuken", "Welpenzaal"] : [] };
          },
        };
      });
      await page.getByRole("button", { name: "+ Nieuwe boeking", exact: true }).click();
      const form = page.locator("form[data-form=booking]");
      const title = form.getByPlaceholder("Welpen of Verhuur externe scouting");
      assert.ok(await title.isVisible());
      assert.equal(await form.getByText("Delen toegestaan").count(), 0);
      assert.deepEqual(await form.locator("select[name=repeat] option").allTextContents(), ["Eenmalig", "Wekelijks", "Eens per 2 weken", "Maandelijks"]);
      const recurrence = form.locator("select[name=repeat]");
      await recurrence.selectOption("once");
      assert.equal(await form.locator("input[name=until]").isEnabled(), false);
      await recurrence.selectOption("monthly");
      const start = form.locator("[name=start]");
      const until = form.locator("[name=until]");
      const rule = form.locator("[name=month_rule]");
      const preview = form.locator("#sp-next-dates");
      const checkNext = async dates => {
        const result = (await preview.innerText()).replaceAll('\u00a0',' ');
        const expected = dates.map(date => new Intl.DateTimeFormat("nl-NL", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(new Date(date)));

        assert.deepEqual(result.split(/\s*\u00b7\s*/).slice(1), expected);
      };
      await start.fill("2027-01-04T19:00");
      await start.blur();
      await checkNext(["2027-02-04","2027-03-04","2027-04-04"]);
      await rule.selectOption({label:"De eerste maandag"});
      await checkNext(["2027-02-01","2027-03-01","2027-04-05"]);
      await until.fill("2027-03-01");
      await checkNext(["2027-02-01","2027-03-01"]);
      await until.fill("");
      await start.fill("2027-01-25T19:00");
      await start.blur();
      await rule.selectOption({label:"De vierde maandag"});
      await checkNext(["2027-02-22","2027-03-22","2027-04-26"]);
      await rule.selectOption({label:"De laatste maandag"});
      await checkNext(["2027-02-22","2027-03-29","2027-04-26"]);
      await start.fill("2027-01-31T02:10");
      await start.blur();
      await checkNext(["2027-02-28","2027-04-25","2027-05-30"]);
      await start.fill("2027-01-31T19:00");
      await start.blur();
      await rule.selectOption("date");
      await checkNext(["2027-02-28","2027-03-31","2027-04-30"]);
      assert.ok(await form.locator("#sp-repeat-hint").isVisible());
      await recurrence.selectOption("once");
      assert.ok(await preview.isHidden());
      await start.fill("2027-01-04T19:00");
      await start.blur();
      await recurrence.selectOption("weekly");
      await start.fill("2027-12-27T19:00");
      await start.blur();
      assert.equal((await preview.innerText()).match(/2028/g)?.length, 3);
      await start.fill("2027-01-04T19:00");
      await start.blur();
      await checkNext(["2027-01-11","2027-01-18","2027-01-25"]);
      await recurrence.selectOption("biweekly");
      await checkNext(["2027-01-18","2027-02-01","2027-02-15"]);
      await recurrence.selectOption("monthly");
      await rule.selectOption("weekday");
      assert.ok(await form.evaluate(f=> f.scrollWidth <= f.clientWidth));
      assert.ok(await form.getByText("Laatste datum (optioneel)").isVisible());
      await form.getByText("Verhuur", { exact: true }).click();
      assert.equal(await recurrence.inputValue(), "monthly");
      const kitchen = form.getByRole("checkbox", { name: "Keuken" });
      const room = form.getByRole("checkbox", { name: "Welpenzaal" });
      const minutes = form.locator("[name=extra_keuken]");
      const endText = form.locator("output[aria-label='Eindtijd Keuken']");
      assert.ok(await minutes.isHidden());
      await room.check();
      await kitchen.check();
      await minutes.fill("60");
      assert.equal(await endText.innerText(), "tot 22:00");
      assert.equal(await form.locator("output[aria-label='Eindtijd Welpenzaal']").innerText(), "tot 21:00");
      await form.locator("[name=end]").fill("2027-01-04T23:30");
      assert.ok((await endText.innerText()).endsWith("00:30"));
      await form.locator("[name=end]").fill("2027-01-04T21:00");
      await kitchen.uncheck();
      assert.ok(await minutes.isDisabled());
      assert.ok(await minutes.isHidden());
      await kitchen.check();
      assert.equal(await minutes.inputValue(), "60");
      assert.ok(await form.evaluate(f=> f.scrollWidth <= f.clientWidth && f.querySelector(".dlg-body").scrollWidth <= f.querySelector(".dlg-body").clientWidth));
      await title.fill("Ongeldig");
      await form.getByText("De eindtijd moet na de starttijd liggen.").waitFor();
      await title.fill("Welpen");
      await form.getByText("Past in de planning.").waitFor();
      await title.fill("Overlap");
      await form.getByText(/Overlap in Keuken, Welpenzaal.*Je kunt opslaan/).waitFor();
      assert.equal(await form.locator(".check.warn").count(), 0);
      assert.equal(await form.getByRole("button", { name: "Opslaan" }).isEnabled(), true);
      assert.ok(await form.evaluate(f => f.scrollWidth <= f.clientWidth));
      await form.getByRole("button", { name: "Opslaan" }).click();
      await form.waitFor({ state: "hidden" });
      await page.getByText("Boeking opgeslagen. Overlap in Keuken, Welpenzaal.").waitFor();
      const mutation = await page.evaluate(() => window.messages.find(message => !message.preview));
      assert.equal(mutation.payload.repeat, "monthly");
      assert.equal(mutation.payload.month_rule, "weekday");
      assert.equal(mutation.payload.kind, "verhuur");
      assert.equal(mutation.payload.rooms.welpenzaal, 18);
      assert.equal("shared" in mutation.payload, false);
      assert.deepEqual(mutation.payload.extra_minutes, { keuken:60 });
      const chip = page.locator("button.chip[data-room=keuken]");
      await chip.waitFor();
      if (viewport.width < 560) {
        assert.match(await chip.innerText(), /Welpenzaal tot 21:00/);
        assert.match(await chip.innerText(), /Keuken tot 22:00/);
      } else {
        assert.match(await page.locator("button.chip[data-room=welpenzaal]").innerText(), /21:00/);
        assert.match(await chip.innerText(), /22:00/);
      }
      await chip.click();
      assert.doesNotMatch(await page.locator("dialog").innerText(), /verlengd/);
      await page.locator("dialog button[data-action=edit]").click();
      await page.locator("input[name=scope][value=future]").check();
      await page.getByText("Verder",{exact:true}).click();
      assert.equal(await minutes.inputValue(),"60");
      assert.equal(await endText.innerText(),"tot 22:00");
      await minutes.fill("0");
      await form.getByText(/Overlap in Keuken, Welpenzaal/).waitFor();
      await form.getByRole("button", { name:"Opslaan" }).click();
      await form.waitFor({state:"hidden"});
      const edit = await page.evaluate(()=>window.messages.find(m=>!m.preview && m.action==="edit"));
      assert.deepEqual(edit.payload.extra_minutes,{});
      assert.equal(edit.payload.scope,"future");
      await chip.click();
      await page.locator("dialog button[data-action=edit]").click();
      await page.getByText("Verder",{exact:true}).click();
      assert.equal(await form.locator("input[name=goal_kabouterzaal]").getAttribute("max"),"20");
      await page.evaluate(()=>window.conflict=true);
      await form.getByRole("button", {name:"Opslaan"}).click();
      await page.getByText(/Mijn invoer verwerpen/).waitFor();
      assert.equal(await form.getByRole("button",{name:"Opslaan"}).isDisabled(),true);
      assert.match(await page.locator(".dlg-alert").innerText(),/Nieuwe titel/);
      await page.getByText(/Mijn invoer verwerpen/).click();
      assert.equal(await title.inputValue(),"Nieuwe titel");
      await page.locator("dialog [data-action=close]").first().click();
      await page.evaluate(()=>document.querySelector("scouting-ruimteplanner").onPush({control:true,status:{},version:1}));
      assert.equal(await page.locator(".footnote").count(),0);
      await chip.click();
      await page.locator("dialog button[data-action=cancel]").click();
      await page.evaluate(()=>window.saved[0].rev="later");
      await page.locator("form[data-form=scope] button[type=submit]").click();
      await page.getByText(/De reeks is gewijzigd/).waitFor();
      assert.equal(await page.evaluate(()=>window.messages.some(m=>m.action==="cancel")),false);
      await page.locator("dialog [data-action=close]").first().click();
      await page.getByRole("button", {name:"Ruimtes",exact:true}).click();
      await page.locator('[data-action=room-edit][data-room=kabouterzaal]').click();
      const climate = page.locator('select[name=climate]');
      await climate.selectOption("");
      assert.equal(await page.locator('input[name=handover]').isVisible(),true);
      await climate.selectOption("climate.test");
      assert.equal(await page.locator('input[name=handover]').isVisible(),false);
      assert.equal(await page.locator('input[name=idle]').getAttribute("max"),"20");
      await page.locator("dialog [data-action=close]").first().click();
      await page.evaluate(()=>document.querySelector("scouting-ruimteplanner").onPush({control:false,status:{
        kabouterzaal:{target:20,actual:14,mode:"actief",error:"Geen bevestiging"}
      },version:1}));
      assert.match(await page.locator(".footnote.warn").innerText(),/Geen bevestiging.*14/);
      assert.match(await page.locator(".footnote.muted").innerText(),/Simulatie/);
      // Three simultaneous groups must remain independently visible and selectable.
      await page.evaluate(async () => {
        const card = document.querySelector("scouting-ruimteplanner");
        const event = window.saved[0];
        window.saved = ["Bevers", "Welpen", "R/S"].map((title, index) => ({
          ...event, title, id: "group" + index, kind: index === 1 ? "verhuur" : "opkomst",
          rooms: { keuken: 17 + index }, start: event.start + 900 * index,
        }));
        card.focusDay = "2027-01-04";
        card.followToday = false;
        await card.refresh();
      });
      for (const view of ["week", "day"]) {
        await page.locator(`[data-action=view][data-view=${view}]`).click();
        await chip.nth(2).waitFor();
        const rects = await chip.evaluateAll(items => items.map(e => e.getBoundingClientRect().toJSON()));
        assert.equal(rects.length, 3);
        for (const [i, rect] of rects.entries()) {
          assert.ok(rect.height > 0 && rect.width > 0);
          for (const other of rects.slice(i + 1)) {
            assert.ok(rect.bottom <= other.top || other.bottom <= rect.top);
          }
        }
      }
      await chip.nth(2).click();
      assert.match(await page.locator("dialog").innerText(), /R\/S/);
      assert.deepEqual(errors, []);
      console.log("Per-room end, midnight, deselect, detail, edit and clear passed.");
      console.log("Chromium " + viewport.width + "px: recurrence, placeholder, removed usage field, overlap feedback and save payload passed.");
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
