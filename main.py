import asyncio
import spotipy
from helper import get_env_data_as_dict, str_to_bool
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth
from twitchAPI.helper import first
from twitchAPI.twitch import Twitch
from twitchAPI.chat import Chat
from twitchAPI.oauth import UserAuthenticator
from twitchAPI.type import AuthScope
from twitchAPI.eventsub.websocket import EventSubWebsocket
from twitchAPI.object.eventsub import ChannelChatMessageEvent, ChatMessageBadge, ChannelBitsUseEvent, ChannelPointsCustomRewardRedemptionData

class YASB:
    SPOTIFY_USER_SCOPE =  'user-modify-playback-state user-read-currently-playing user-read-playback-state'
    TWITCH_USER_SCOPE  = [AuthScope.BITS_READ, AuthScope.CHANNEL_READ_REDEMPTIONS, AuthScope.USER_READ_CHAT, AuthScope.CHAT_EDIT, AuthScope.CHAT_READ]

    def __init__(self, env_path='.env', market='US'):
        """
        YASB Constructor:
        env_path  Path to file containing key=value configurations
        market    Spotify requires market as country codes: https://en.wikipedia.org/wiki/ISO_3166-2 for search feature, defaults to "US"
        """
        env_vars =  get_env_data_as_dict(env_path)
        self.market = market
        self.twitch_app_id      = env_vars.get("TWITCH_APP_ID")
        self.twitch_app_secret  = env_vars.get("TWITCH_APP_SECRET")
        self.spotify_app_id          =  env_vars.get("SPOTIFY_APP_ID")
        self.spotify_app_secret      =  env_vars.get("SPOTIFY_APP_SECRET")
        self.sp_auth = SpotifyOAuth(client_id=self.spotify_app_id, client_secret=self.spotify_app_secret, redirect_uri='http://127.0.0.1:9090', scope=self.SPOTIFY_USER_SCOPE, cache_path=".cache")

    def run(self):
        asyncio.run(self.twitch_auth())
        self.spotify_auth()
        while True:
            asyncio.run(self.artist_cover_art())

    async def twitch_auth(self):
        print("Attempting to authenticate as bot ID " + self.twitch_app_id)
        twitch = await Twitch(self.twitch_app_id, self.twitch_app_secret)

        auth = UserAuthenticator(twitch, self.TWITCH_USER_SCOPE, force_verify=False)
        print("Being redirected to Twitch.tv to authorize bot to access channel as your twitch user account")
        # User authorization
        token, refresh_token = await auth.authenticate()
        await twitch.set_user_authentication(token, self.TWITCH_USER_SCOPE, refresh_token)

        # Connect to chat
        self._chat = await Chat(twitch)
        
        user = await first(twitch.get_users())
        print("Creating websockets, chat session, and subbing to channel for notifs")
        # Create websocket
        eventsub = EventSubWebsocket(twitch)
        eventsub.start()
        self._chat.start()
        print("Bot initialized and listening.")
        await eventsub.listen_channel_bits_use(user.id, self.on_bits)
        await eventsub.listen_channel_points_custom_reward_redemption_add(user.id, self.on_channelpointredemption)
        await eventsub.listen_channel_chat_message(user.id, user.id, self.on_message)

        await self._chat.join_room(user.id)

    def spotify_auth(self):
        token_info = self.sp_auth.get_cached_token()
        print("Attempting to authenticate to Spotify as AppID: " + get_env_data_as_dict('.env').get("SPOTIFY_APP_ID"))

        if token_info is None:
            print("No cached token found. Starting OAuth flow...")
            access_token = self.sp_auth.get_access_token()
        else:
            if self.sp_auth.is_token_expired(token_info):
                print("Refreshing expired token...")
                token_info = self.sp_auth.refresh_access_token(token_info['refresh_token'])
            access_token = token_info['access_token']
            print("Spotify token acquired...")

        self._sp = spotipy.Spotify(auth=access_token)

    def get_spotify_client(self):
        token_info = self.sp_auth.get_cached_token()
        if self.sp_auth.is_token_expired(token_info):
            print("Refreshing Spotify token...")
            token_info = self.sp_auth.refresh_access_token(token_info['refresh_token'])
        access_token = token_info['access_token']
        return spotipy.Spotify(auth=access_token)

    # https://dev.twitch.tv/docs/eventsub/eventsub-subscription-types/#channelchatmessage
    async def on_message(self, data: ChannelChatMessageEvent):
        allow_mods = str_to_bool(get_env_data_as_dict('.env').get("ALLOW_MODS", True))
        allow_free_song = str_to_bool(get_env_data_as_dict('.env').get("ALLOW_FREE", False))
        songreq_prefix = get_env_data_as_dict('.env').get("CMD_PREFIX", '!sr').lower()

        message = data.event.message.text.split()
        badges: ChatMessageBadge = data.event.badges
        
        if(len(message) >=2 and message[0].lower() == songreq_prefix):
            for badge in badges:
                if((badge.set_id == "moderator" and allow_mods) or badge.set_id == "broadcaster"):
                    await self.spotify_add_queue(message[1], data.event.chatter_user_name)
                    return
            if allow_free_song:
                await self.spotify_add_queue(message[1], data.event.chatter_user_name)
                return

        if(len(message) >=1 and message[0].lower() == '!song'):
            await self.currently_playing()

        if(len(message) >=1 and message[0].lower() == '!songqueue'):
            await self.next_songs()

        if (len(message) >=1 and message[0].lower() == '!skip' and data.event.chatter_user_name == 'weltmacht'):
            self.skip_song()

    # https://dev.twitch.tv/docs/eventsub/eventsub-subscription-types/#channelbitsuse
    async def on_bits(self, data: ChannelBitsUseEvent):
        song_bit_amount = get_env_data_as_dict('.env').get("BIT_AMOUNT", 25)
        message = data.event.message.text.split()

        if(str(data.event.bits) == song_bit_amount):
            await self.spotify_add_queue(message[1], data.event.chatter_user_name)

    # https://dev.twitch.tv/docs/eventsub/eventsub-subscription-types/#channelchannel_points_custom_reward_redemptionadd
    async def on_channelpointredemption(self, data: ChannelPointsCustomRewardRedemptionData):
        message = data.event.user_input.split()
        song_point_amount = get_env_data_as_dict('.env').get("POINT_AMOUNT", 1111)

        if(data.event.reward.cost == int(song_point_amount)):
            await self.spotify_add_queue(message[0], data.event.chatter_user_name)

    async def spotify_add_queue(self, uri: str, username: str):
        max_song_length = get_env_data_as_dict('.env').get("MAX_SONG_LENGTH", 1200)

        devices = self.get_spotify_client().devices()
        active_device = next((d for d in devices['devices'] if d['is_active']), None)
                              
        if active_device:
            try:
                track = self.get_spotify_client().track(uri)

                duration_sec = track['duration_ms']/ 1000

                if duration_sec >= int(max_song_length):
                    await self._chat.send_message(self._chat.username, f"Error adding to queue: @{username} - Reason: Song too damn long!")
                self.get_spotify_client().add_to_queue(uri)
            except SpotifyException as e:
                await self._chat.send_message(self._chat.username, f"Error adding to queue: @{username} - Reason: {e.msg}")
                print(f"⚠️ Error adding to queue: {e.msg}")
        else:
            await self._chat.send_message(self._chat.username, "No active device found. Open Spotify and click play to activate device!")
            print("No active device found. Open Spotify and click play to activate device!")

    async def currently_playing(self):
        response = self.get_spotify_client().queue()
        song_name = response['currently_playing']['name']
        artist_name = response['currently_playing']['artists'][0]['name']
        link = response['currently_playing']['external_urls']['spotify']

        if song_name and artist_name:
            await self._chat.send_message(self._chat.username, f"Current song: {song_name} - {artist_name} - {link}")
        else:
            await self._chat.send_message(self._chat.username, f"No song playing in Spotify!")

    async def next_songs(self):
        response = self.get_spotify_client().queue()

        queue_str = "Next 5 songs: "

        for i, track in enumerate(response['queue'][:5], start=1):
            song_name = track['name']
            artist_name = track['artists'][0]['name']
            queue_str += f"#{i} {song_name} - {artist_name} "
            if i < 5:
                queue_str += "| "

        if response['queue']:
            await self._chat.send_message(self._chat.username, f"{queue_str}")
        else:
            await self._chat.send_message(self._chat.username, f"No songs in spotify queue or no device(click play in Spotify)!")

    def search_songs(self):
        """
        TODO: Add get_spotify_client().search(limit=1, type='track', market=self.market)
        """
        pass

    def skip_song(self):
        devices = self.get_spotify_client().devices()
        active_device = next((d for d in devices['devices'] if d['is_active']), None)
        if active_device:
            try:
                self.get_spotify_client().next_track(active_device["id"])
            except SpotifyException as e:
                print("Welt couldn't skip for some reason!")

    async def artist_cover_art(self):
        """
        TODO: When next song plays, grab URL To album art and show album art URL in some browser window or something, however RIFF was sort of describing it
        right now just checking previous known song ID to current song ID periodically, unless there is a way to have spotify signal us, Iverhead will know he actually devs
        """
        if self.song_id != self.get_spotify_client().track.get("id"):
            self.song_id = self.get_spotify_client().track.get("id")
            self.song_url = self.get_spotify_client().track['album']['image']['url']

        await asyncio.sleep(5)

if __name__ == "__main__":
    bot = YASB()
    bot.run()