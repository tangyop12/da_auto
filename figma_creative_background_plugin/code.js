figma.showUI(__html__, { width: 460, height: 760 });

function hexToRgb(hex) {
  const normalized = hex.replace("#", "");
  return {
    r: parseInt(normalized.slice(0, 2), 16) / 255,
    g: parseInt(normalized.slice(2, 4), 16) / 255,
    b: parseInt(normalized.slice(4, 6), 16) / 255,
  };
}

function findPageByName(pageName) {
  if (!pageName) {
    return figma.currentPage;
  }
  return figma.root.children.find((page) => page.name === pageName) || null;
}

function ensurePage(pageName) {
  const existing = findPageByName(pageName);
  if (existing) {
    return existing;
  }
  const page = figma.createPage();
  page.name = pageName;
  return page;
}

async function loadPage(page) {
  await page.loadAsync();
  return page;
}

function findTemplateOnPage(page, templateName) {
  return page.findOne((node) => {
    return node.type === "FRAME" && node.name === templateName;
  });
}

async function loadTextNodeFonts(node) {
  if (node.type !== "TEXT") {
    return;
  }
  if (node.fontName === figma.mixed) {
    throw new Error(`Text node "${node.name}" uses mixed fonts. Normalize it before running the plugin.`);
  }
  await figma.loadFontAsync(node.fontName);
}

async function setTextSlots(root, textSlots) {
  for (const [slotName, slotValue] of Object.entries(textSlots || {})) {
    const node = root.findOne((candidate) => candidate.type === "TEXT" && candidate.name === slotName);
    if (!node) {
      continue;
    }
    await loadTextNodeFonts(node);
    node.characters = String(slotValue == null ? "" : slotValue);
  }
}

function setImageFill(targetNode, imageByteArray) {
  const imageBytes = Uint8Array.from(imageByteArray);
  const image = figma.createImage(imageBytes);
  const imagePaint = {
    type: "IMAGE",
    scaleMode: "FILL",
    imageHash: image.hash,
  };

  if ("fills" in targetNode) {
    targetNode.fills = [imagePaint];
    return;
  }
  throw new Error(`Node "${targetNode.name}" does not support fills.`);
}

function nextPlacement(template, index) {
  const spacing = 120;
  const columnWidth = template.width + spacing;
  const rowHeight = template.height + spacing;
  const columns = 2;
  const row = Math.floor(index / columns);
  const column = index % columns;
  return {
    x: 80 + column * columnWidth,
    y: 80 + row * rowHeight,
  };
}

async function exportFrame(frame, filename) {
  const bytes = await frame.exportAsync({ format: "PNG" });
  figma.ui.postMessage({
    type: "download-export",
    filename,
    bytes: Array.from(bytes),
  });
}

function describeNode(node, depth) {
  const base = {
    id: node.id,
    name: node.name,
    type: node.type,
    visible: node.visible,
  };
  if ("width" in node) {
    base.width = Math.round(node.width);
  }
  if ("height" in node) {
    base.height = Math.round(node.height);
  }
  if ("x" in node) {
    base.x = Math.round(node.x);
  }
  if ("y" in node) {
    base.y = Math.round(node.y);
  }
  if (node.type === "TEXT") {
    base.characters = node.characters.slice(0, 180);
    base.fontSize = node.fontSize;
  }
  if (depth > 0 && "children" in node) {
    base.children = node.children.slice(0, 40).map((child) => describeNode(child, depth - 1));
  }
  return base;
}

function removeExistingTemplate(page, templateName) {
  const existing = findTemplateOnPage(page, templateName);
  if (existing) {
    existing.remove();
  }
}

async function createTextNode(name, characters, style) {
  const node = figma.createText();
  await loadTextNodeFonts(node);
  node.name = name;
  node.characters = characters;
  node.fontSize = style.fontSize;
  node.lineHeight = { value: style.lineHeightPx, unit: "PIXELS" };
  node.fills = [{
    type: "SOLID",
    color: hexToRgb(style.colorHex),
    opacity: style.opacity == null ? 1 : style.opacity,
  }];
  node.resize(style.width, node.height);
  node.textAutoResize = "HEIGHT";
  return node;
}

function addCard(frame, x, y, width, height) {
  const card = figma.createFrame();
  card.name = "copy_overlay";
  card.layoutMode = "VERTICAL";
  card.primaryAxisSizingMode = "AUTO";
  card.counterAxisSizingMode = "FIXED";
  card.itemSpacing = 12;
  card.paddingTop = 32;
  card.paddingRight = 28;
  card.paddingBottom = 32;
  card.paddingLeft = 28;
  card.cornerRadius = 28;
  card.fills = [{ type: "SOLID", color: hexToRgb("#FFF8F1"), opacity: 0.84 }];
  card.strokes = [{ type: "SOLID", color: hexToRgb("#E0D5C8"), opacity: 0.4 }];
  card.strokeWeight = 1;
  card.effects = [
    {
      type: "DROP_SHADOW",
      color: { r: 0, g: 0, b: 0, a: 0.1 },
      offset: { x: 0, y: 20 },
      radius: 32,
      spread: 0,
      visible: true,
      blendMode: "NORMAL",
    },
  ];
  card.resize(width, height);
  card.x = x;
  card.y = y;
  frame.appendChild(card);
  return card;
}

async function populateVisibleCopy(card, variant) {
  const style = variant === "landscape"
    ? {
        eyebrowSize: 24,
        headlineSize: 58,
        bodySize: 24,
        lineMultiplier: 1.12,
        width: 360,
      }
    : {
        eyebrowSize: 26,
        headlineSize: 64,
        bodySize: 24,
        lineMultiplier: 1.12,
        width: 480,
      };

  const headline2 = await createTextNode("slot_headline_2", "Secondary hook", {
    width: style.width,
    fontSize: style.eyebrowSize,
    lineHeightPx: Math.round(style.eyebrowSize * 1.18),
    colorHex: "#3A8D7D",
    opacity: 0.95,
  });
  const headline1 = await createTextNode("slot_headline_1", "Primary performance line", {
    width: style.width,
    fontSize: style.headlineSize,
    lineHeightPx: Math.round(style.headlineSize * style.lineMultiplier),
    colorHex: "#1E2522",
  });
  const description1 = await createTextNode("slot_description_1", "Support sentence with benefit details.", {
    width: style.width,
    fontSize: style.bodySize,
    lineHeightPx: Math.round(style.bodySize * 1.35),
    colorHex: "#33403B",
    opacity: 0.9,
  });

  card.appendChild(headline2);
  card.appendChild(headline1);
  card.appendChild(description1);
}

async function addHiddenCopyBank(frame, variant, width) {
  const bank = figma.createFrame();
  bank.name = "copy_bank_hidden";
  bank.layoutMode = "VERTICAL";
  bank.primaryAxisSizingMode = "AUTO";
  bank.counterAxisSizingMode = "FIXED";
  bank.itemSpacing = 8;
  bank.paddingTop = 16;
  bank.paddingBottom = 16;
  bank.paddingLeft = 16;
  bank.paddingRight = 16;
  bank.cornerRadius = 16;
  bank.fills = [{ type: "SOLID", color: hexToRgb("#FFFFFF"), opacity: 0.96 }];
  bank.resize(width, 80);
  bank.x = frame.width + 80;
  bank.y = 40;
  bank.visible = false;
  frame.appendChild(bank);

  const meta = await createTextNode("slot_creative_id", "creative_id", {
    width: width - 32,
    fontSize: 16,
    lineHeightPx: 22,
    colorHex: "#111827",
  });
  bank.appendChild(meta);

  for (let index = 3; index <= 5; index += 1) {
    const headline = await createTextNode(`slot_headline_${index}`, `Alternate headline ${index}`, {
      width: width - 32,
      fontSize: variant === "landscape" ? 24 : 26,
      lineHeightPx: variant === "landscape" ? 30 : 32,
      colorHex: "#111827",
    });
    bank.appendChild(headline);
  }

  for (let index = 2; index <= 5; index += 1) {
    const description = await createTextNode(`slot_description_${index}`, `Alternate description ${index}`, {
      width: width - 32,
      fontSize: 18,
      lineHeightPx: 26,
      colorHex: "#374151",
      opacity: 0.95,
    });
    bank.appendChild(description);
  }
}

async function createTemplateFrame(page, spec) {
  const frame = figma.createFrame();
  frame.name = spec.templateName;
  frame.resize(spec.width, spec.height);
  frame.clipsContent = true;
  frame.fills = [{ type: "SOLID", color: hexToRgb("#F4F0E6") }];
  page.appendChild(frame);

  const background = figma.createRectangle();
  background.name = spec.backgroundTargetName;
  background.resize(spec.width, spec.height);
  background.fills = [{ type: "SOLID", color: hexToRgb("#DCEFEA") }];
  background.x = 0;
  background.y = 0;
  frame.appendChild(background);

  const overlay = spec.variant === "landscape"
    ? addCard(frame, 52, 54, 416, spec.height - 108)
    : addCard(frame, 56, 64, spec.width - 112, 424);
  await populateVisibleCopy(overlay, spec.variant);
  await addHiddenCopyBank(frame, spec.variant, spec.variant === "landscape" ? 340 : 420);

  return frame;
}

async function bootstrapTemplates(options) {
  const templatePage = await loadPage(ensurePage(options.templatePageName));
  const specs = [
    {
      variant: "landscape",
      templateName: options.landscapeTemplateName,
      width: 1200,
      height: 628,
      backgroundTargetName: options.backgroundTargetName,
    },
    {
      variant: "square",
      templateName: options.squareTemplateName,
      width: 1200,
      height: 1200,
      backgroundTargetName: options.backgroundTargetName,
    },
  ];

  if (options.replaceExisting) {
    specs.forEach((spec) => removeExistingTemplate(templatePage, spec.templateName));
  }

  const createdFrames = [];
  for (const [index, spec] of specs.entries()) {
    if (findTemplateOnPage(templatePage, spec.templateName)) {
      throw new Error(`Template already exists on "${templatePage.name}": ${spec.templateName}`);
    }
    const frame = await createTemplateFrame(templatePage, spec);
    frame.x = 80 + index * (frame.width + 120);
    frame.y = 80;
    createdFrames.push(frame);
  }

  await figma.setCurrentPageAsync(templatePage);
  figma.viewport.scrollAndZoomIntoView(createdFrames);
  figma.ui.postMessage({
    type: "bootstrap-complete",
    createdFrames: createdFrames.map((frame) => ({
      nodeId: frame.id,
      name: frame.name,
      width: frame.width,
      height: frame.height,
    })),
  });
}

async function applyPayload(payload, options) {
  const templatePage = findPageByName(options.templatePageName);
  if (!templatePage) {
    throw new Error(`Template page not found: ${options.templatePageName}`);
  }
  await loadPage(templatePage);

  const outputPage = await loadPage(ensurePage(options.outputPageName));
  const createdFrames = [];
  let placementIndex = 0;

  for (const entry of payload.entries || []) {
    for (const frameSpec of entry.frames || []) {
      const template = findTemplateOnPage(templatePage, frameSpec.template_name);
      if (!template) {
        throw new Error(
          `Template frame not found on page "${templatePage.name}": ${frameSpec.template_name}. Run "Create Google Templates" first or update the payload.`
        );
      }

      const duplicate = template.clone();
      duplicate.name = frameSpec.output_name;
      outputPage.appendChild(duplicate);

      const position = nextPlacement(template, placementIndex);
      duplicate.x = position.x;
      duplicate.y = position.y;
      placementIndex += 1;

      const backgroundTarget = duplicate.findOne((node) => node.name === frameSpec.background_target_name);
      if (!backgroundTarget) {
        throw new Error(
          `Background target "${frameSpec.background_target_name}" not found in duplicated frame "${duplicate.name}".`
        );
      }
      const backgroundImage = frameSpec.background_image || {};
      if (!backgroundImage.bytes) {
        throw new Error(`Frame "${frameSpec.output_name}" has no decoded background image bytes.`);
      }
      setImageFill(backgroundTarget, backgroundImage.bytes);

      await setTextSlots(duplicate, frameSpec.text_slots || {});

      createdFrames.push({
        nodeId: duplicate.id,
        name: duplicate.name,
        exportFilename: frameSpec.export_filename,
      });

      if (options.exportFrames) {
        await exportFrame(duplicate, frameSpec.export_filename);
      }
    }
  }

  await figma.setCurrentPageAsync(outputPage);
  const viewportNodes = [];
  for (const frame of createdFrames) {
    const node = await figma.getNodeByIdAsync(frame.nodeId);
    if (node) {
      viewportNodes.push(node);
    }
  }
  figma.viewport.scrollAndZoomIntoView(viewportNodes);
  figma.ui.postMessage({ type: "apply-complete", createdFrames });
}

async function captureSelection() {
  const selection = figma.currentPage.selection.filter((node) => "exportAsync" in node);
  if (!selection.length) {
    throw new Error("Select one or more frames or groups to capture.");
  }

  const nodes = [];
  for (const node of selection) {
    const bytes = await node.exportAsync({ format: "PNG" });
    nodes.push({
      id: node.id,
      name: node.name,
      filename: `${node.name.replace(/[^a-zA-Z0-9_-]+/g, "_") || "reference"}_${node.id.replace(/[:;]/g, "_")}.png`,
      imageBytes: Array.from(bytes),
      metadata: describeNode(node, 2),
    });
  }

  figma.ui.postMessage({
    type: "selection-captured",
    payload: {
      fileName: figma.root.name,
      pageName: figma.currentPage.name,
      nodes,
    },
  });
}

figma.ui.onmessage = async (message) => {
  if (message.type === "bootstrap-templates") {
    try {
      await bootstrapTemplates({
        templatePageName: message.templatePageName,
        landscapeTemplateName: message.landscapeTemplateName,
        squareTemplateName: message.squareTemplateName,
        backgroundTargetName: message.backgroundTargetName,
        replaceExisting: Boolean(message.replaceExisting),
      });
    } catch (error) {
      figma.ui.postMessage({
        type: "apply-error",
        message: error instanceof Error ? error.message : String(error),
      });
    }
    return;
  }

  if (message.type === "apply-payload") {
    try {
      await applyPayload(message.payload, {
        templatePageName: message.templatePageName,
        outputPageName: message.outputPageName,
        exportFrames: Boolean(message.exportFrames),
      });
    } catch (error) {
      figma.ui.postMessage({
        type: "apply-error",
        message: error instanceof Error ? error.message : String(error),
      });
    }
    return;
  }

  if (message.type === "close-plugin") {
    figma.closePlugin();
    return;
  }

  if (message.type === "capture-selection") {
    try {
      await captureSelection();
    } catch (error) {
      figma.ui.postMessage({
        type: "apply-error",
        message: error instanceof Error ? error.message : String(error),
      });
    }
  }
};
