-- Start Nuts & Milk Japan through its original title/menu and stage loader.
-- The Kit supplies a launch-only image with the game's stage operand changed;
-- this script sends ordinary controller input and reads native CPU RAM only.

local requested = tonumber(os.getenv("NUTS_MILK_PLAYTEST_STAGE") or "")
if requested == nil or requested < 1 or requested > 50 or requested ~= math.floor(requested) then
    error("NUTS_MILK_PLAYTEST_STAGE must be in range 1..50")
end

local machine = manager.machine
local cpu = machine.devices[":maincpu"]
if cpu == nil or cpu.spaces["program"] == nil then
    error("MAME NES main CPU program space is unavailable")
end
local memory = cpu.spaces["program"]

local select_field = nil
local start_field = nil
for _, port in pairs(machine.ioport.ports) do
    for _, field in pairs(port.fields) do
        local name = string.lower(field.default_name or "")
        if field.player == 0 and name == "p1 select" then
            select_field = field
        elseif field.player == 0 and name == "p1 start" then
            start_field = field
        end
    end
end
if select_field == nil or start_field == nil then
    error("MAME NES player-one Select and Start inputs are unavailable")
end

local frame = 0
local start_frame = nil
local ready = false
local ready_path = os.getenv("NUTS_MILK_PLAYTEST_READY")
local silent = os.getenv("RETROLARIUM_TEST_SILENT") == "1"
-- The title defaults to GAME A. Four Select presses enter DESIGN instead.
-- Starting directly keeps both built-in editor mode ($8E) and attract mode off.

local function write_ready()
    if ready_path == nil or ready_path == "" then
        return
    end
    local file = io.open(ready_path, "w")
    if file == nil then
        error("Could not write the Nuts & Milk native-ready marker")
    end
    file:write('{"stage":', tostring(requested), ',"frame":', tostring(frame), ',"ram":[')
    for index = 0, 175 do
        if index > 0 then
            file:write(",")
        end
        file:write(tostring(memory:read_u8(0x06ff - index)))
    end
    file:write(
        '],"editor_mode":',
        tostring(memory:read_u8(0x8e)),
        ',"attract_mode":',
        tostring(memory:read_u8(0xa7)),
        ',"bonus_step":',
        tostring(memory:read_u8(0x8f)),
        ',"player_x":',
        tostring(memory:read_u8(0x723)),
        ',"player_y":',
        tostring(memory:read_u8(0x720)),
        "}\n"
    )
    file:close()
end

local function on_frame()
    frame = frame + 1
    if silent then
        machine.sound.ui_mute = true
    end

    if frame == 230 then
        start_field:set_value(1)
    elseif frame == 233 then
        start_field:clear_value()
    end

    if
        not ready
        and frame > 230
        and memory:read_u8(0x0020) == requested
        and memory:read_u8(0x008e) == 0
        and memory:read_u8(0x00a7) == 0
        and memory:read_u8(0x00e5) == 0
        and memory:read_u8(0x002e) == 1
    then
        if start_frame == nil then
            start_frame = frame
        elseif frame >= start_frame + 60 then
            ready = true
            machine.video.throttled = true
            write_ready()
            print(string.format("Nuts & Milk native stage ready: stage=%d frame=%d", requested, frame))
        end
    end
    if not ready and frame > 1800 then
        error(string.format("Nuts & Milk did not reach Stage %d through the native title path", requested))
    end
end

retrolarium_nuts_milk_playtest = emu.register_frame_done(on_frame, "frame")
